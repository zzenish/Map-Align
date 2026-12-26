# Map-Align

**Nepal Road Repair 4.4.0** is an offline QGIS plugin for aligning road vectors to highway surveys and fixing routing gaps in Nepal.

[Download the plugin ZIP](./Nepal_Road_Repair_4.4.0.zip?raw=true) · [Full guide](./nepal_road_repair/README.md) · [Source code](./nepal_road_repair/)

A side road can touch a highway on the map and still be a dead end for routing. Map-Align connects verified junctions, keeps overpasses separate and flags uncertain links for review.

## Quick start

1. In QGIS, open **Plugins → Manage and Install Plugins → Install from ZIP** and select the downloaded ZIP.
2. Open **Nepal Road Repair → GalliMaps**. Choose your road and highway survey shapefiles and a new output folder.
3. Enable **Ordered survey fit** to adjust road geometry. Leave it off for topology checks and repairs.
4. Select **Run repair → Map review** to compare **Before** and **After**.

Map-Align exports separate map and routing layers. Your original files stay unchanged.

Tested on QGIS 3.40.6 for Linux · [GPL-3.0-or-later](./nepal_road_repair/LICENSE) · [Data credits](./nepal_road_repair/samples/NOTICE.txt)
