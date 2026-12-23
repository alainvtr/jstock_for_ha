"""Lecture de la sauvegarde JStock dans le dossier caché de Google Drive.

JStock (Android et PC) enregistre une archive
``jstock-<uuid>-checksum=<n>-date=<ms>-version=<v>.zip`` dans le dossier
« données d'application » de Google Drive. Ce dossier n'est lisible qu'avec
l'identifiant OAuth de l'application qui l'a créé : c'est à l'utilisateur de
fournir cet identifiant lors de la configuration.

L'archive contient l'arborescence de JStock, dont
``<pays>/portfolios/<portefeuille>/*.csv`` : les mêmes fichiers que ceux
lus par la source « dossier ».

Ce module ne dépend que d'aiohttp, pas de Home Assistant.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import io
from pathlib import Path, PurePosixPath
import re
import secrets
from urllib.parse import unquote, urlencode
import zipfile

import aiohttp

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
FILES_URL = "https://www.googleapis.com/drive/v3/files"
SCOPE = "https://www.googleapis.com/auth/drive.appdata"
# Les identifiants OAuth « application de bureau » acceptent une redirection
# vers l'ordinateur local, sur n'importe quel port. Rien n'y écoute : la page
# d'arrivée affiche une erreur, et l'utilisateur recopie son adresse.
REDIRECT_URI = "http://127.0.0.1:8765/"
# Début du nom des sauvegardes JStock (UUID fixe de l'application).
BACKUP_PREFIX = "jstock-fe78440e-e0fe-4efb"
TIMEOUT = aiohttp.ClientTimeout(total=60)
PORTFOLIO_FILES = (
    "buyportfolio.csv",
    "sellportfolio.csv",
    "dividendsummary.csv",
    "depositsummary.csv",
    "portfolio-real-time-info.json",
)


class DriveError(Exception):
    """Erreur d'accès à Google Drive."""


class DriveAuthError(DriveError):
    """Autorisation refusée ou révoquée : il faut se reconnecter."""


@dataclass
class Backup:
    file_id: str
    name: str
    saved_at: datetime | None  # date de la sauvegarde, lue dans le nom du fichier


def new_pkce() -> tuple[str, str]:
    """Renvoie (verifier, challenge) pour l'échange OAuth sécurisé PKCE."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def build_auth_url(client_id: str, challenge: str) -> str:
    return AUTH_URL + "?" + urlencode(
        {
            "client_id": client_id,
            "redirect_uri": REDIRECT_URI,
            "response_type": "code",
            "scope": SCOPE,
            "access_type": "offline",
            "prompt": "consent",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )


def extract_code(pasted: str) -> str | None:
    """Accepte l'adresse complète de la page d'arrivée, ou le code seul."""
    pasted = (pasted or "").strip()
    if not pasted:
        return None
    match = re.search(r"(?:^|[?&])code=([^&#\s]+)", pasted)
    if match:
        return unquote(match.group(1))
    if "://" in pasted or "?" in pasted or "=" in pasted:
        return None  # une adresse sans code (accès refusé, par exemple)
    return pasted


def parse_backup_date(name: str) -> datetime | None:
    match = re.search(r"-date=(\d+)", name)
    if not match:
        return None
    return datetime.fromtimestamp(int(match.group(1)) / 1000, tz=timezone.utc)


async def _token_request(session: aiohttp.ClientSession, data: dict) -> dict:
    async with session.post(TOKEN_URL, data=data, timeout=TIMEOUT) as resp:
        payload = await resp.json(content_type=None)
        if resp.status == 400 and payload.get("error") in ("invalid_grant", "invalid_client", "unauthorized_client"):
            raise DriveAuthError(payload.get("error_description") or payload.get("error"))
        if resp.status != 200:
            raise DriveError(f"Google a répondu {resp.status} : {payload}")
        return payload


async def exchange_code(
    session: aiohttp.ClientSession, client_id: str, client_secret: str, code: str, verifier: str
) -> dict:
    """Échange le code contre des jetons (dont le jeton de renouvellement)."""
    return await _token_request(
        session,
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "code_verifier": verifier,
            "grant_type": "authorization_code",
            "redirect_uri": REDIRECT_URI,
        },
    )


async def refresh_access_token(
    session: aiohttp.ClientSession, client_id: str, client_secret: str, refresh_token: str
) -> tuple[str, int]:
    payload = await _token_request(
        session,
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
    )
    return payload["access_token"], int(payload.get("expires_in", 3600))


async def find_backup(session: aiohttp.ClientSession, access_token: str) -> Backup | None:
    """Cherche la sauvegarde JStock la plus récente dans le dossier caché."""
    params = {
        "spaces": "appDataFolder",
        "q": f"name contains '{BACKUP_PREFIX}' and trashed = false",
        "fields": "files(id,name,modifiedTime)",
        "orderBy": "modifiedTime desc",
        "pageSize": "10",
    }
    async with session.get(
        FILES_URL, params=params, headers={"Authorization": f"Bearer {access_token}"}, timeout=TIMEOUT
    ) as resp:
        if resp.status == 401:
            raise DriveAuthError("jeton refusé")
        if resp.status != 200:
            raise DriveError(f"Liste Drive : HTTP {resp.status}")
        files = (await resp.json(content_type=None)).get("files", [])
    if not files:
        return None
    best = max(files, key=lambda f: (parse_backup_date(f["name"]) or datetime.min.replace(tzinfo=timezone.utc)))
    return Backup(file_id=best["id"], name=best["name"], saved_at=parse_backup_date(best["name"]))


async def download_backup(session: aiohttp.ClientSession, access_token: str, file_id: str) -> bytes:
    async with session.get(
        f"{FILES_URL}/{file_id}",
        params={"alt": "media"},
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=TIMEOUT,
    ) as resp:
        if resp.status == 401:
            raise DriveAuthError("jeton refusé")
        if resp.status != 200:
            raise DriveError(f"Téléchargement Drive : HTTP {resp.status}")
        return await resp.read()


def list_portfolios(zip_bytes: bytes) -> list[tuple[str, str]]:
    """Liste les portefeuilles (pays, nom) présents dans l'archive."""
    found = set()
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
        for name in archive.namelist():
            parts = PurePosixPath(name).parts
            if len(parts) >= 4 and parts[-3] == "portfolios" and parts[-1] == "buyportfolio.csv":
                found.add((parts[-4], parts[-2]))
    return sorted(found)


def extract_portfolio(zip_bytes: bytes, country: str, portfolio: str, dest: Path) -> int:
    """Extrait les fichiers d'un portefeuille dans ``dest``. Renvoie leur nombre."""
    dest.mkdir(parents=True, exist_ok=True)
    for old in PORTFOLIO_FILES:  # pas de fichier périmé d'une sauvegarde précédente
        (dest / old).unlink(missing_ok=True)
    count = 0
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
        for name in archive.namelist():
            parts = PurePosixPath(name).parts
            if (
                len(parts) >= 4
                and parts[-4:-1] == (country, "portfolios", portfolio)
                and parts[-1] in PORTFOLIO_FILES
            ):
                target = dest / parts[-1]
                tmp = target.with_suffix(target.suffix + ".tmp")
                tmp.write_bytes(archive.read(name))
                tmp.replace(target)
                count += 1
    return count
