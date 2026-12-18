# JStock pour Home Assistant

Intégration Home Assistant qui affiche un portefeuille boursier tenu dans
[JStock](https://jstock.org) : valeur, plus-values, cours du jour, quantités,
PRU et dividendes.

## Comment ça marche

JStock Android sauvegarde le portefeuille dans le dossier caché « données
d'application » de Google Drive, que seule l'application JStock peut lire.
On passe donc par **JStock PC**, qui recharge cette sauvegarde au démarrage
et l'écrit en clair dans `%USERPROFILE%\.jstock\<version>\<pays>\portfolios\<nom>\` :

| Fichier | Contenu |
|---|---|
| `buyportfolio.csv` | lignes d'achat détenues |
| `sellportfolio.csv` | ventes réalisées |
| `dividendsummary.csv` | dividendes perçus |
| `depositsummary.csv` | dépôts et retraits d'espèces |
| `portfolio-real-time-info.json` | derniers cours vus par JStock |

```
Téléphone (JStock) ──sauvegarde──▶ Google Drive (caché)
                                        │ au lancement
                                        ▼
                                   JStock PC ──script──▶ HA : /share/jstock/<portefeuille>/
                                                              │
                                        cours Yahoo Finance ──▶ intégration « JStock »
```

## Installation

### 1. Copier les fichiers vers Home Assistant (PC Windows)

1. Dans Home Assistant, installez l'add-on **Samba share** (Paramètres >
   Modules complémentaires), définissez un utilisateur et un mot de passe, démarrez-le.
2. Sur le PC, ouvrez une fois `\\homeassistant.local\share` dans l'explorateur
   et enregistrez les identifiants (case « Mémoriser »).
3. Copiez le dossier `tools\windows` de ce dépôt sur le PC, ouvrez PowerShell
   dedans et testez :
   ```powershell
   .\sync_jstock.ps1
   ```
   Le fichier `%LOCALAPPDATA%\jstock_sync.log` garde la trace de chaque copie.
4. Automatisez avec une tâche planifiée (chaque jour à 19 h et à l'ouverture de session) :
   ```powershell
   .\install_task.ps1 -At "19:00"
   ```
   Ajoutez `-LaunchJStock` pour que la tâche ouvre JStock, le laisse recharger
   la sauvegarde Drive (90 s par défaut, `-WaitSeconds`), le ferme puis copie.
   Indiquez `-JStockExe` si JStock n'est pas dans `C:\Program Files\JStock\jstock.exe`.

Si `homeassistant.local` ne répond pas, utilisez l'adresse IP :
`-Destination "\\192.168.1.20\share\jstock"`.

### 2. Installer l'intégration

**Avec HACS** : HACS > menu ⋮ > Dépôts personnalisés > ajoutez
`https://github.com/alainvtr/jstock_for_ha` (type « Intégration »), installez
« JStock », puis redémarrez Home Assistant.

**À la main** : copiez `custom_components/jstock` dans `/config/custom_components/`
et redémarrez.

Puis Paramètres > Appareils et services > Ajouter une intégration > **JStock** :

* **Dossier** : `/share/jstock` (ou le dossier d'un portefeuille). S'il y a
  plusieurs portefeuilles, l'assistant vous demande lequel suivre ; ajoutez
  l'intégration plusieurs fois pour en suivre plusieurs.
* **Source des cours** : *Yahoo Finance* (cours en direct, avec repli sur les
  cours JStock si Yahoo ne répond pas) ou *Derniers cours enregistrés par JStock*.
* **Intervalle** : 15 minutes par défaut. Les fichiers sont relus à chaque fois.

### 3. Tableau de bord

Le fichier [`dashboards/jstock.yaml`](dashboards/jstock.yaml) contient un
tableau de bord prêt à coller (synthèse, tableau des lignes, graphique).
Les instructions sont en tête du fichier.

## Capteurs créés

**Appareil « Portefeuille <nom> »** : valeur, prix de revient, plus-value
latente (€ et %), variation du jour (€ et %), plus-values réalisées,
dividendes cumulés / de l'année / sur 12 mois, performance totale
(latente + réalisée + dividendes), espèces (désactivé par défaut).
Le capteur « Valeur » porte aussi en attributs la liste des lignes et la synthèse.

**Un appareil par valeur détenue** : cours, valeur, quantité, PRU,
plus-value (€ et %), variation du jour %, dividendes cumulés.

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
