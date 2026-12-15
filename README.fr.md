# TP-Link Powerline (non officiel) pour Home Assistant

[English](README.md)

Pilotez les boîtiers CPL Wi-Fi TP-Link (gamme TL-WPA) depuis Home Assistant :
activer ou couper chaque bande Wi-Fi, redémarrer le boîtier, suivre le réseau CPL.
L'intégration vise aussi les autres répéteurs et boîtiers CPL TP-Link qui exposent la
même interface web (`tplinkplc.net`).

> [!IMPORTANT]
> Projet **non officiel**, **ni affilié à TP-Link, ni approuvé ni soutenu par TP-Link**.
> « TP-Link » et les noms de modèles sont des marques de leurs propriétaires, cités
> uniquement pour indiquer les appareils pris en charge.
> L'intégration utilise l'interface web locale du boîtier, non documentée, qui peut
> changer avec une mise à jour du firmware. Utilisation à vos risques.

## Appareils pris en charge

La prise en charge est décrite par des **profils de modèle**
(`custom_components/tplink_plc/profiles/`). Chaque fonction d'un profil a un statut :

| Statut | Signification | Entité créée |
|---|---|---|
| `verified` | testé sur un vrai boîtier | oui |
| `captured` | vu dans des captures de l'interface web, pas encore testé | oui |
| `unconfirmed` | supposition, **à confirmer** | seulement avec l'option *Fonctions expérimentales* |

### TL-WPA7617

| Fonction | Statut | Remarques |
|---|---|---|
| Interrupteur Wi-Fi 5 GHz | captured | bloc `33\|2,1,0`, champ `bEnable` |
| Interrupteur Wi-Fi 2,4 GHz | captured | bloc `33\|1,1,0`, champ `bEnable` |
| Interrupteur des voyants | verified | bloc `112\|1,0,0`, champ `enable` ; allumés et éteints depuis Home Assistant |
| Appareils connectés | captured | bloc `13\|1,0,0` ; compte les clients Wi-Fi en ligne, comme l'interface web (l'entrée filaire, le routeur, n'est pas comptée) |
| Détection du modèle, firmware, version matérielle, numéro de série | captured | bloc `0\|1,0,0` (`modelName`, `softVer`, `hardVer`, `deviceId`) |
| Boutons suspendre / reprendre l'interrogation | — | suspendre : rien n'est envoyé au boîtier pendant 30 min, pour laisser l'interface web libre ; reprendre : interroge aussitôt |
| Bouton de redémarrage | **à confirmer** | code 6, envoyé comme le fait l'interface web ; non testé |
| Voisins CPL, débits, état du réseau | **à confirmer** | l'interface web n'en affiche aucun : source inconnue, non créés |

Emplacements lus sur un TL-WPA7617 (matériel 1.0, firmware 1.0.10 Build 220701).
Les commutations depuis Home Assistant ne sont pas encore testées sur le matériel.

Autres modèles : aucun pour l'instant. [Ajoutez le vôtre](CONTRIBUTING.md#add-a-model), sans écrire de code.

## Installation

Nécessite Home Assistant **2026.3** ou plus récent.

### Avec la Marketplace (HACS)

Home Assistant 2026.11 et plus : **Paramètres → Marketplace**, ajoutez
`https://github.com/marcbnf/ha-tplink-wpa` comme dépôt personnalisé (catégorie
*Intégration*), installez **TP-Link Powerline (unofficial)** puis redémarrez.
Versions plus anciennes avec HACS : mêmes étapes dans HACS.

### À la main

Copiez `custom_components/tplink_plc/` depuis ce dépôt (ou décompressez `tplink_plc.zip`
d'une release) dans `config/custom_components/tplink_plc/` et redémarrez Home Assistant.

## Configuration

**Paramètres → Appareils et services → Ajouter une intégration → TP-Link Powerline (unofficial)** :

1. Saisissez l'adresse du boîtier (par exemple `192.168.0.100`) et le mot de passe de son interface web.
2. L'intégration se connecte pour les tester. Si le modèle n'est pas détecté, choisissez son profil.

Options (**Configurer** sur l'intégration) :

- **Intervalle d'interrogation** : 60 s par défaut, de 60 à 3600 s. Ces boîtiers sont lents : ne
  descendez pas en dessous. Chaque interrogation prend la session unique du boîtier : un
  intervalle plus long rend plus rares les déconnexions de l'interface web.
- **Fonctions expérimentales** : crée aussi les entités des fonctions *à confirmer*.
  Merci de signaler si elles fonctionnent.

**Reconfigurer** permet de changer l'adresse ; un mot de passe refusé ouvre une
demande de **réauthentification**.

## Fonctionnement, et ce que l'intégration ne fera jamais

- Une seule connexion TCP persistante par boîtier : le boîtier lie sa session à la
  connexion qui s'est authentifiée. Les requêtes partent une par une. Si la connexion
  tombe ou si la session expire, l'intégration se reconnecte une fois et réessaie.
- Un interrupteur lit le bloc, ne modifie **que le champ ciblé** (et les champs associés
  déclarés par le profil, comme `bSecCheck` pour le Wi-Fi), puis réécrit le bloc, comme
  l'interface web. La clé Wi-Fi fait partie de ce bloc : elle est renvoyée telle quelle et
  ne reste en mémoire que le temps de la requête. Elle n'est **jamais stockée**, ni
  journalisée, ni exposée dans les entités ou les diagnostics.
- L'intégration n'envoie **jamais** de réinitialisation usine (code 5) ni de commande
  shell (code 0), quel que soit le profil, et ne lit qu'avec le code 2 (lecture de blocs).
- Le boîtier bloque les connexions 2 heures après 10 échecs. L'intégration lit d'abord le
  compteur et n'envoie jamais de mot de passe quand il ne reste qu'un essai.
- Mots de passe, jetons de session, clés Wi-Fi et codes WPS ne sont jamais journalisés.

## Limites connues

- Couper la bande Wi-Fi par laquelle Home Assistant joint le boîtier le rend injoignable.
  Reliez le boîtier en Ethernet ou en CPL.
- Le boîtier n'accepte **qu'une session** : se connecter à son interface web met fin à
  celle de Home Assistant, et inversement. Quand l'intégration voit qu'on lui a pris la
  session, elle se retire pendant 10 minutes : les entités sont indisponibles et rien
  n'est interrogé, donc l'interface web ne vous déconnecte pas. Actionner un interrupteur
  depuis Home Assistant reprend la session aussitôt. Déconnectez-vous de l'interface web
  (ou fermez-la) quand vous avez fini : l'intégration reprend au bout des 10 minutes.
- Sur ce boîtier, l'interface web et Home Assistant calculent le même identifiant de
  session : il arrive que l'interrogation suivante reprenne la session sans que
  l'intégration s'en aperçoive, et que l'interface web soit déconnectée. Avant d'ouvrir
  l'interface web, appuyez sur le bouton **Suspendre l'interrogation 30 min** : les
  entités deviennent indisponibles et rien n'est envoyé au boîtier pendant 30 minutes.
  **Reprendre l'interrogation** (ou actionner un interrupteur) reprend la session aussitôt.
- Une connexion refusée juste après un tel conflit est retentée une fois à la mise à
  jour suivante avant que Home Assistant redemande le mot de passe.

## Dépannage

Activez les journaux de débogage (les secrets y sont masqués) :

```yaml
logger:
  logs:
    custom_components.tplink_plc: debug
```

Téléchargez les diagnostics depuis la page de l'appareil (identifiants et SSID masqués)
et joignez-les à une [issue](https://github.com/marcbnf/ha-tplink-wpa/issues).

## Développement

```sh
python3.14 -m venv .venv && .venv/bin/pip install -r requirements_test.txt
.venv/bin/pytest            # les tests du client utilisent un faux boîtier TDDP sur 127.0.0.1
docker compose up -d        # Home Assistant sur http://localhost:8123, intégration montée en lecture seule
```

Le client (`custom_components/tplink_plc/tddp/`) ne dépend pas de Home Assistant.
Pour explorer un boîtier sans rien y écrire :

```sh
cd custom_components/tplink_plc
TPLINK_PASSWORD=... python -m tddp --host 192.168.0.100 read "33|2,1,0"
```

## Licence

[MIT](LICENSE).
