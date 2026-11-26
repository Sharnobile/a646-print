# a646-print

Petit outil Windows pour imprimer une étiquette d'expédition (PDF ou image) sur une imprimante
thermique Bluetooth **A646** (100 × 150 mm, 203 dpi), sans pilote : l'étiquette est envoyée
directement en **TSPL** via Bluetooth RFCOMM (profil SPP).

> Version **0.1.0-beta** : testé sur une seule imprimante A646. Les autres modèles TSPL
> 4 pouces peuvent fonctionner, mais les réglages de calage (`SHIFT`, `FEED`) sont propres à l'A646.

## Fonctions

- Ouverture d'un **PDF** (multi-pages) ou d'une **image** (PNG, JPG, BMP, GIF, TIFF, WEBP)
- **Recadrage à la souris**, ratio 2:3 verrouillable, rotation 90°, rotation automatique des zones paysage
- Conversion noir et blanc 800 × 1200 points (seuil réglable, ou tramage pour les photos)
- **Aperçu** exact de ce qui sera imprimé
- Impression en plusieurs copies, avec recalage automatique (`GAPDETECT`) et avance jusqu'à la barre de découpe

## Utilisation

### Exécutable (recommandé)

Téléchargez `a646-print.exe` dans les [Releases](../../releases), puis :
- double-cliquez dessus pour choisir un fichier, ou
- glissez un PDF ou une image sur l'exécutable.

### Depuis les sources

```bash
pip install -r requirements.txt
python a646_print.py [etiquette.pdf]
```

Sous Windows, `Imprimer etiquette A646.bat` accepte aussi le glisser-déposer.

## Premier lancement

1. Appairez l'imprimante dans **Paramètres Windows > Bluetooth**.
2. Au premier clic sur **Imprimer**, saisissez son adresse Bluetooth (format `AA:BB:CC:DD:EE:FF`).
   Elle se trouve dans *Gestionnaire de périphériques > Bluetooth > l'imprimante > Propriétés > Détails >
   Adresse du périphérique Bluetooth*.
3. L'adresse est enregistrée dans `%APPDATA%\a646-print\config.json` (modifiable via le bouton **Imprimante...**).

## Réglages TSPL utilisés

Chaque étiquette est envoyée en une tâche :

```
SIZE 100 mm,150 mm
GAP 3 mm,0 mm
GAPDETECT          ; recalage sur l'espace entre étiquettes
DIRECTION 1
REFERENCE 0,0
SHIFT -24          ; correction du calage vertical (3 mm)
OFFSET 0 mm
CLS
BITMAP 0,0,100,1200,0,<données>
PRINT 1,1
FEED 128           ; avance de 16 mm jusqu'à la barre de découpe
```

Notes sur l'A646 :
- elle accepte le **TSPL** mais **pas le ZPL** ni l'ESC/POS ;
- `OFFSET` / `SET TEAR` et `BACKFEED` décalent le calage : ils ne sont pas utilisés ;
- en cas de papier décalé, ouvrez puis refermez le capot (le bouton d'avance seul ne recale pas).

## Licence

MIT
