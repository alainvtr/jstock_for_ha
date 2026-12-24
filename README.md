# JStock for HA

Intégration Home Assistant qui affiche un portefeuille boursier tenu dans
[JStock](https://jstock.org) : valeur, plus-values, cours du jour, quantités,
PRU et dividendes.

> Projet personnel et non officiel, sans lien avec l'auteur de JStock.
> « JStock » désigne ici le logiciel dont on lit les fichiers.

## Comment ça marche

JStock Android sauvegarde le portefeuille sur Google Drive, dans le dossier
caché « données d'application » : un fichier zip qui contient les fichiers
du portefeuille.

| Fichier | Contenu |
|---|---|
| `buyportfolio.csv` | lignes d'achat détenues |
| `sellportfolio.csv` | ventes réalisées |
| `dividendsummary.csv` | dividendes perçus |
| `depositsummary.csv` | dépôts et retraits d'espèces |
| `portfolio-real-time-info.json` | derniers cours vus par JStock |

L'intégration peut récupérer ces fichiers de deux façons :

* **Google Drive (recommandé, sans PC)** : elle lit directement la dernière
  sauvegarde sur Google Drive, avec les identifiants OAuth de JStock que vous
  saisissez vous-même. Voir [Source Google Drive](#source-google-drive).
* **Dossier** : JStock PC importe la sauvegarde (menu « chargement depuis le
  cloud », à faire à la main), ce qui écrit les fichiers en clair dans
  `%USERPROFILE%\.jstock\<version>\<pays>\portfolios\<nom>\` ; un script
  Windows les copie ensuite vers Home Assistant (FTP ou Samba). C'est la
  méthode décrite dans [Installation](#installation).

```
                         ┌──────────── source Google Drive ────────────┐
Téléphone (JStock) ──▶ Google Drive (caché)                             ▼
                         │ chargement manuel                  intégration « JStock for HA »
                         ▼                                              ▲     ▲
                    JStock PC ──FTP ou Samba──▶ /share/jstock/<nom>/ ───┘     │
                                   (source Dossier)          cours Yahoo Finance
```

## Installation

### 1. Copier les fichiers vers Home Assistant (source Dossier seulement)

> Avec la source Google Drive, passez directement à l'étape 2.

Le script `tools\windows\sync_jstock.ps1` copie les fichiers vers le dossier
`/share/jstock` de Home Assistant, au choix par **FTP** ou par **partage Windows (Samba)**.
Copiez le dossier `tools\windows` sur le PC et ouvrez une invite de commandes
(ou PowerShell) dedans.

Windows bloque par défaut les scripts PowerShell téléchargés. Lancez-les donc
toujours sous cette forme, qui marche aussi bien depuis l'invite de commandes
que depuis PowerShell :

```
powershell -ExecutionPolicy Bypass -File .\sync_jstock.ps1 <options>
```

Dans la suite, `.\sync_jstock.ps1 …` et `.\install_task.ps1 …` sont à lire
de cette façon. La tâche planifiée créée par `install_task.ps1` le fait déjà
d'elle-même.

**Le pays.** JStock range les portefeuilles par pays (`France`, `Malaysia`…)
et crée un « My Portfolio » vide dans chaque pays que vous avez ouvert une fois.
Indiquez `-Country France` (le nom du dossier sous `.jstock\1.0.7\`) pour ne copier
que vos portefeuilles français. Sans cette option, tous les pays sont copiés, et un
nom présent dans plusieurs pays devient `My Portfolio (France)`, `My Portfolio (Malaysia)`…

**Option A, add-on FTP**

Dans les commandes ci-dessous, `192.168.1.20` est un **exemple** : mettez
l'adresse IP de votre Home Assistant (Paramètres > Système > Réseau, ou
l'adresse que vous tapez dans le navigateur pour ouvrir HA).

1. Ouvrez l'add-on FTP, onglet **Configuration**. Le compte à utiliser est un
   des utilisateurs de la liste `users` : son `username` et son `password`.
   Cet utilisateur doit avoir `share: true` (accès au dossier `share`) et
   `allow_upload: true` (envoi, création de dossier et renommage des fichiers).
   `allow_dirlist` et `allow_download` ne sont pas nécessaires. Vous pouvez
   créer un utilisateur dédié, par exemple `jstock`, avec seulement ces deux droits.
2. Enregistrez ce compte une fois et testez la copie :
   ```powershell
   .\sync_jstock.ps1 -FtpHost 192.168.1.20 -Country France -SaveFtpCredential
   ```
   Une fenêtre Windows demande le nom d'utilisateur et le mot de passe de
   l'add-on FTP. Ils sont enregistrés chiffrés dans
   `%LOCALAPPDATA%\jstock_ftp.xml`, lisibles seulement par votre compte Windows.
   Les fois suivantes, `-SaveFtpCredential` est inutile. Remettez-le seulement
   si le mot de passe change.

   Le script envoie les fichiers dans `share/jstock/<portefeuille>/`
   (`-FtpPath` pour changer, `-FtpPort` si le port n'est pas 21, `-FtpSsl` si
   l'add-on impose le FTPS).
3. Automatisez avec une tâche planifiée (chaque jour à 19 h et à l'ouverture de session) :
   ```powershell
   .\install_task.ps1 -At "19:00" -FtpHost 192.168.1.20 -Country France
   ```

**Option B, add-on Samba share**

1. Installez et démarrez l'add-on **Samba share**, ouvrez une fois
   `\\homeassistant.local\share` dans l'explorateur et mémorisez les identifiants.
2. Testez puis automatisez :
   ```powershell
   .\sync_jstock.ps1
   .\install_task.ps1 -At "19:00"
   ```
   Si `homeassistant.local` ne répond pas : `-Destination "\\192.168.1.20\share\jstock"`.

Le fichier `%LOCALAPPDATA%\jstock_sync.log` garde la trace de chaque copie.

**Au quotidien** : après une modification sur Android et sa sauvegarde sur le
Drive, faites « charger depuis le cloud » dans JStock PC. La tâche planifiée
copiera ensuite les fichiers vers HA. JStock PC ne recharge pas le cloud tout
seul au démarrage.

**Où arrivent les fichiers.** Le script recrée dans Home Assistant un
sous-dossier par portefeuille JStock, avec le même nom que dans JStock :

```
/share/jstock/
├── My Portfolio/            ← un portefeuille
│   ├── buyportfolio.csv
│   ├── sellportfolio.csv
│   ├── dividendsummary.csv
│   ├── depositsummary.csv
│   └── portfolio-real-time-info.json
└── PEA/                     ← un 2e portefeuille éventuel
    └── ...
```

Lancez le script **avant** d'ajouter l'intégration. Inutile de déposer les fichiers
à la main. Si vous le faites quand même, respectez ce rangement par sous-dossier.

### 2. Installer l'intégration

**Avec HACS** : HACS > menu ⋮ > Dépôts personnalisés > ajoutez
`https://github.com/alainvtr/jstock_for_ha` (type « Intégration »), installez
« JStock for HA », puis redémarrez Home Assistant.

**À la main** : copiez `custom_components/jstock` dans `/config/custom_components/`
et redémarrez.

Puis Paramètres > Appareils et services > Ajouter une intégration > **JStock for HA** :

* **Dossier** : `/share/jstock`, le dossier parent, même s'il ne contient que des
  sous-dossiers. L'intégration cherche les portefeuilles dedans. S'il y en a
  plusieurs, l'assistant vous demande lequel suivre ; ajoutez l'intégration une
  fois par portefeuille pour en suivre plusieurs. L'appareil créé porte le nom du
  sous-dossier (« Portefeuille My Portfolio »).
* **Source des cours** : *Yahoo Finance* (cours en direct, avec repli sur les
  cours JStock si Yahoo ne répond pas) ou *Derniers cours enregistrés par JStock*.
* **Intervalle** : 15 minutes par défaut. Les fichiers sont relus à chaque fois.
* **Reconstituer l'historique de la valeur** : activé par défaut, voir
  [Historique depuis le premier achat](#historique-depuis-le-premier-achat).

### 3. Tableau de bord

![Exemple de tableau de bord](docs/tableau_de_bord.jpg)

Deux fichiers au même contenu, au choix :

* [`dashboards/jstock.yaml`](dashboards/jstock.yaml) : un **tableau de bord
  séparé** « Bourse » (Paramètres > Tableaux de bord > Ajouter, puis éditeur de
  configuration brute).
* [`dashboards/jstock_view.yaml`](dashboards/jstock_view.yaml) : un **onglet**
  « Portefeuille » à ajouter à un tableau de bord existant, par exemple celui
  par défaut : crayon > « + » à droite des onglets > menu ⋮ > « Modifier en
  YAML », puis collez le fichier.

Dans les deux cas, seuls les deux graphiques du bas nomment un capteur :
remplacez `sensor.portefeuille_my_portfolio_valeur` par le vôtre, et
`jstock:valeur_my_portfolio` par l'identifiant indiqué dans l'attribut
« statistique_historique » du capteur Valeur (suffixe `_drive` pour la source
Google Drive).

### Historique depuis le premier achat

Le graphique « Historique du portefeuille » montre la valeur du portefeuille
mois par mois depuis votre premier achat, y compris la période où vous
déteniez des actions vendues depuis. L'intégration la reconstitue :

* elle rejoue vos achats (`buyportfolio.csv`) et vos ventes (`sellportfolio.csv`,
  qui garde pour chaque lot vendu sa date et son prix d'achat) pour connaître
  les quantités détenues chaque jour ;
* elle multiplie par le cours de clôture du jour, récupéré sur Yahoo Finance
  (week-ends et fériés : dernière clôture connue) ;
* pour une action que Yahoo ne connaît plus (radiée, rachetée...), le cours
  est approximé par une ligne droite entre ses prix connus : prix d'achat, prix
  de vente, et cours actuel si vous la détenez encore. L'attribut
  « historique_approxime » du capteur Valeur les liste.

Le calcul complet n'a lieu qu'une fois, en tâche de fond, dès l'installation
(une requête Yahoo par action, détenue ou vendue). Ensuite, un seul
passage par jour ajoute les derniers jours ; il refait tout si vos opérations
changent (achat, vente, correction). Les cours déjà téléchargés sont gardés
dans `/config/.storage/jstock_history_*`. Afficher le tableau de bord ne
déclenche aucun calcul ni aucune requête.

Le résultat est une **statistique externe** de Home Assistant (un point par
jour, quelques milliers de lignes dans la base) : elle ne dépend pas du recorder, donc une
exclusion de `sensor.portefeuille_*` ne la gêne pas. Les devises multiples
et les dividendes ne sont pas pris en compte : c'est la
valeur des titres détenus, pas la performance.

## Source Google Drive

La sauvegarde JStock est une archive `jstock-…-date=…zip` rangée dans le
dossier caché « données d'application » de votre Google Drive. Elle contient
les mêmes fichiers CSV, et son nom donne la date de la sauvegarde.

Google ne laisse lire ce dossier qu'avec l'**identifiant OAuth de JStock**.
L'intégration ne le contient pas : c'est vous qui le saisissez, pour accéder à
**vos propres données**. Il figure dans le code source GPL de JStock PC, fichier
[`src/assets/authentication/drive/client_secrets.json`](https://github.com/yccheok/jstock/blob/master/src/assets/authentication/drive/client_secrets.json)
(valeurs `client_id` et `client_secret`).

À savoir :
* l'écran de connexion Google affichera « JStock » ;
* l'accès est en lecture seule sur le dossier de JStock (`drive.appdata`), et
  révocable à tout moment dans votre compte Google (Sécurité > Applications tierces) ;
* si Google désactive un jour l'application JStock, cette source cessera de
  fonctionner : il restera la source « Dossier ».

**Installation** : Ajouter une intégration > JStock for HA > « Google Drive ».

1. Collez l'ID client et le secret client.
2. Ouvrez le lien proposé et connectez-vous avec le compte Google de vos
   sauvegardes JStock. Google vous renvoie ensuite vers une page
   `http://127.0.0.1:8765/?…code=…` qui ne s'affiche pas : c'est normal.
   Copiez son adresse complète et collez-la dans Home Assistant.
3. Choisissez le portefeuille (par exemple `France / My Portfolio`).

L'intégration vérifie la sauvegarde à chaque mise à jour (15 minutes par défaut)
et ne la télécharge que si elle a changé. La ligne grise du tableau de bord
affiche alors « sauvegarde JStock du … », la date de votre dernière sauvegarde
depuis Android. Si Google retire l'autorisation, Home Assistant propose de
vous reconnecter (Paramètres > Appareils et services).

Pour passer de la source « Dossier » à « Google Drive » : ajoutez l'intégration
avec la source Google Drive, vérifiez-la, puis supprimez l'ancienne. Vous
pouvez ensuite arrêter la tâche planifiée sur le PC.

## Capteurs créés

Tout est regroupé sur un seul appareil **« Portefeuille <nom> »** :

**Synthèse** : valeur, prix de revient, plus-value
latente (€ et %), variation du jour (€ et %), plus-values réalisées,
dividendes cumulés / de l'année / sur 12 mois, performance totale
(latente + réalisée + dividendes), espèces (désactivé par défaut).
Le capteur « Valeur » porte aussi en attributs la liste des lignes et la synthèse.
Un capteur de diagnostic « Fichiers JStock mis à jour » donne l'heure de la
dernière copie reçue : pratique pour une automatisation qui vous prévient si
la copie depuis le PC s'arrête. Le tableau de bord affiche aussi un
avertissement au-delà de 2 jours sans nouvelle copie.
Le capteur « Plus-values réalisées » porte en attribut l'historique des ventes par
valeur (quantité, prix de revient, montant de vente, plus-value, dividendes perçus),
y compris les actions entièrement vendues.

**Pour chaque valeur détenue**, sur ce même appareil : le **cours** et la
**valeur** (par exemple « Air Liquide SA – cours »). Six autres capteurs par
valeur existent mais sont **désactivés par défaut** : quantité, PRU,
plus-value (€ et %), variation du jour %, dividendes cumulés. Leurs valeurs
restent dans les attributs du capteur « Valeur » du portefeuille, que le
tableau de bord utilise. Activez-en un (Paramètres > Entités, filtre
« désactivées ») si vous voulez son historique ou l'utiliser dans une automatisation.

## Calculs

* Le **PRU** est le prix de revient net total divisé par la quantité, comme
  dans JStock : les titres reçus gratuitement (prix 0) le font baisser.
* La **plus-value latente** porte sur les lignes encore détenues ; les
  **plus-values réalisées** viennent de `sellportfolio.csv`.
* Les montants ne sont pas convertis entre devises : le portefeuille est
  supposé dans une seule devise (EUR).

## Développement

```bash
pip install -r requirements_test.txt
pytest
```
Les tests utilisent un portefeuille d'exemple fictif (`tests/fixtures`).
