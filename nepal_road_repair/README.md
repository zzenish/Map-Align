# Nepal Road Repair 4.4.0

Offline Python plugin for QGIS Desktop. Tested with QGIS 3.40.6 on Linux through PyQGIS, the QGIS plugin loader and a Qt test harness. No pip dependencies are needed at runtime. The package uses Qt-compatible enum names for modern QGIS builds. Other versions and Windows have not been independently tested. The code is GPL-3.0-or-later. Data attribution and ODbL terms are in samples/NOTICE.txt.

## Version 4.4 • Ordered survey fit

1. Open a blank QGIS project, then Plugins → Manage and Install Plugins → Install from ZIP. Choose Nepal_Road_Repair_4.4.0.zip. Restart QGIS after upgrading. Open Nepal Road Repair → GalliMaps.
2. Select sample_road.shp and sample_highway.shp with their original sidecars. Pick a writable output folder. Check **Ordered survey fit**. Leave imagery, survey preview, OSM overrides and Reviewed bridges empty for this workflow. Run repair. With every option off the earlier topology-only mode remains available.
3. Open Map review → Aligned roads to compare Before and After at the same scale. The ring marks a survey station. Gain is the decrease in distance from that station to the nearest matched corridor line. One example per 100 m interval is shown when improvement exceeds 0.5 m. These are selected examples. survey_check.csv contains all 5 m checkpoints. A zero displayed to two decimals means below rounding precision.
4. road_fitted.shp preserves the input CRS, field table, original feature boundaries and IDs. routing_edges.shp contains the selected, split graph in the local metric CRS. Join on rr_from and rr_to. Use rr_parent to recover source attributes. Enforce motor_ok and oneway. direction records the evidence source. Unknown direction is an assumption in the test router. Do not connect all geometric intersections or replace original IDs. Keep road_repair.gpkg for complete attributes and diagnostics.
5. The highway survey stays unchanged. The algorithm matches candidate projections in both directions with Viterbi dynamic programming, penalises backtracking and refuses jumps. It leaves competing bends, unsupported spans, bridges, locked roads, endpoints and shared coordinates fixed. The 5.8 m maximum can be reduced. Clear runs must span at least 28 m with separation at most 8 m and compatible heading and speed along the survey. The software tapers movement toward fixed points, checks intersections and rolls back regressions. A 5 m checkpoint worsening by more than 0.5 m blocks the ordered run. The separate survey proposal layer can move junctions. It never enters the fitted output.
6. Verify survey date, authority, current road position, bridge inventory and rights before releasing changes. A closer fit to the supplied reference is not an independent measurement of pavement accuracy. The two-file ordered mode uses no imagery. RGB processing and preview remain separate modes. Maximum input size per run remains 500 km and 20,000 records per layer.
7. Open a saved result through Load run and select the complete result folder. External imagery is optional for review and must be added separately. For the Baitadi demonstration use the IDs in fit_examples.csv under Aligned roads, J040 under Repaired junctions and 252694248 under Pending review.

### Withholding a stretch from the ordered fit

Enter the corridor and survey distances in metres in Review holds, for example `NH03_1:20900-21265,NH03_1:28560-28700`. Use survey_check.csv for the chainage and corridor label. The intervals use the assembled survey direction in this input pair. Check it again after any survey change. Each interval keeps the original line with a 25 m buffer and a smooth transition at each boundary. The export checks that all matched survey stations inside the intervals retain their starting distances. Start a fresh run after entering the holds. The saved results include review_holds.csv and matching rows under Pending review. Earlier outputs stay intact. Reopen a saved run to inspect it, then copy its intervals to the form for any fresh run. IDs for the selected sample sites can change between runs.

The ordered workflow also checks survey coverage beyond matched sections, separate motor components and one-way links lacking a path back. Extract boundaries can generate legitimate flags. It never fills a gap from proximity alone. The routing shapefile stores the access flags. Consult reviewed_edges in the GeoPackage for the full tag set. A gap or a one-way check is a lead for review.

## Interactive map review

1. Install Nepal_Road_Repair_4.4.0.zip using Plugins → Manage and Install Plugins → Install from ZIP. Restart QGIS if you upgraded an older copy. Begin in a blank project.
2. Open Nepal Road Repair → GalliMaps. Either select both original shapefiles, choose an output folder and press Run repair → Map review, or press Load run and select a complete, extracted 4.2, 4.3 or 4.4 result folder containing summary.json. Load run verifies the recorded file checksums and feature hashes. Keep an untouched copy of the run. It opens the output as a new layer group without running any scripts in the folder. The input fields remain separate for future runs.
3. Pick a category, search by site or road ID and select a row. Previous and Next navigate the filtered table. Before and the button beside it switch layers at a fixed map extent. Zoom to site centres the selected check again. Back to setup returns to the dialog. Closing the dock restores the prior visibility settings.
4. Pending review contains the ranked checks. Faults shows its offset and gap subset. A check can concern the same location as another check. Repaired junctions lists corroborated splits, including a count of segment ends within 2 mm of the vertex. Protected crossings keep their levels separate. Proposed moves are independent survey alternatives. These lists overlap. A selection never approves an edit or bridge.
5. The dock uses read-only output layers. Only the current run is shown during comparisons with other 4.4 runs. Turn off any other duplicate road layers. For a background, add your own authorised georeferenced image below the results. Saved runs do not include or automatically reopen external imagery. The two-file topology mode keeps road positions unchanged. Check grade, legal access, directions and alignment independently before release.
6. For the Baitadi sample, try Faults and search for 8.74, Repaired junctions and search for J040, Pending review and search for 252694248, then Protected crossings and search for J116.

## Using the 4.4 network outputs

Start from the original shapefiles, including all sidecars. Run with Reviewed bridges empty. The 4.4 workflow adds the **00 Network review** group to Review.qgz. Turn off the other layers before comparing networks. Double-click a row in the plugin to inspect it. For a project opened without the plugin, open the attribute table of Ranked checks and zoom to the selected row.

1. The network layer retains the original feature lineage and only splits at corroborated vertices. The bridge_test layer adds eligible OSM bridge hypotheses. The routed copies assume bidirectional travel where direction is unknown. They serve local testing only.
2. The reviewed_edges layer and reviewed_nodes table represent the selected graph. Use rr_from and rr_to as node identifiers, especially where two levels cross. The graph keeps existing geometry in a topology run. The survey preview never becomes the selected graph. In an RGB run the selected graph includes supported image edits. A four-arm junction with two nearly straight through roads, a distinct structure and no risk flags can receive separate node IDs. Check other mixed levels in grade_audit.csv. Do not rebuild graph IDs by snapping coordinates.
3. The bridge comparison uses the OSM way at the original endpoints. A link must have two matching endpoints, a compatible bridge tag, matching road class and route, acceptable approach angles, a length over 5 and at most 60 m, at most 6 m survey separation and no unexpected intersection or access conflict. The survey never supplies a continuous replacement road across the gap. A missing OSM link stays a lead. A trial does not prove a bridge is open.
4. Verify current inventory, vehicle permissions, direction and geometry with the road owner. Only then enter the corresponding numeric OSM way ID under Reviewed bridges. Separate multiple IDs with commas. Run repair into a new folder and inspect reviewed_edges. The plugin rejects unknown IDs, ambiguous IDs, survey preview approvals and bridges missing from the directed control paths. Changing input files clears the field. Save the decision and independent evidence in your change register. The plugin does not publish data.
5. Inspect survey_candidate separately. This alternative starts from original positions in all three modes. It proposes moving shared junctions as a group, with millimetre rounding on proposed target positions and tapered shifts on every arm. It skips risky junctions and rejects new crossings or lost contacts. Source roads retain their IDs through rr_parent. The limits are independent of the Maximum shift box, which controls the ordinary fit. Tier A covers up to 5.8 m. Tier B covers over 5.8 through 30 m and needs independent evidence. Tier C marks larger differences for field review. No survey-only tier constitutes approval. Class limits may be stricter. A path can follow its parent junction by at most 6 m. The limit is 8 m for tracks and service roads, 10 m for residential, 12 m for unclassified, 16 m for tertiary and 25 m for secondary roads. Junctions are also limited to 32 percent of the shortest incident segment.
6. For off-highway RGB checks, select Include side roads with RGB. This additionally scans eligible motor roads without a matching survey route code. It protects shared points. Check imagery dates, positional control and shaded bends manually. Paths, flagged structures, access conflicts and unsupported areas remain protected. The image detector searches existing road corridors. It cannot reliably map arbitrary missing roads.
7. The existing Input and checks tab remains available for individual undershoots, overshoots, offset reference lines and explicit node repairs. Inspect every suggested edge before exporting. For the two-file workflow, near misses and possible stubs are review flags. Proximity alone never joins a trail to a highway.

### Reading the audit

- review_queue.csv lists ranked, geolocated issues. Entries can describe the same place under different checks. endpoint_audit.csv counts source endpoints farther than 0.5 m from any other feature. open_ends counts degree-one nodes of the split network. These counts have different definitions.
- schema_audit.csv keeps original IDs alongside normalised keys. Transfer requires both unique way endpoints in order plus compatible length and a Hausdorff distance up to 5 m. The script reverses one-way direction for reversed geometry, retains source restrictions and flags attribute disagreements. An all-zero direction field is uncertain. Unknown values remain unknown in direction_source even when the original columns contain zero. The selected network stores effective tags. Absence of a tag is not evidence of permission.
- audit_log.csv records both graph scenarios. junction_transfers.csv records proposed and held sites, the intended target and actual movement in the survey alternative. Inspect survey_regressions.csv for runs where survey distance increased by over 0.5 m. survey_comparison.csv measures every 5 m over the matched chainage common to the comparison, using the same survey as the fitting input. It excludes the added bridge. These distances do not establish accuracy on pavement.
- directed_routes.csv checks both directions between outermost eligible corridor controls using the local motor network and class-based model speeds. Speed figures are assumptions. It excludes ineligible paths and known restrictions. No turn relations, temporary closures, live traffic, legal speed verification or production routing engine are included. routes.csv retains the separate length-only corridor controls. For overlapping projects use the new graph IDs within one run only.
- Run python verify_results.py in the output directory. SHA256.txt covers the regular files. feature_hashes.json covers feature attributes and geometry in the GeoPackage. QGIS can change SQLite bookkeeping on opening the file, so database headers and auxiliary tables are excluded. summary.json contains input hashes and computed measures. Changed project settings can change the project checksum. If a file is missing, do not mix output directories.
- Current scope is a local extract. Run neighbouring districts in overlapping metric windows and reconcile cross-boundary IDs before routing across them. Nationwide unattended release and national runtime have not been tested.


## Original fitting modes

The 4.0 survey-only fit could move a road toward an edge even when its distance to the GPS line decreased. Start with the original files. Do not stack another fit on the old corrected file. The new GalliMaps workflow has three modes.

- IMAGE uses the selected local Road imagery file. By default the route code and nearby survey select eligible roads. The optional side road scan adds eligible local motor roads. RGB evidence determines lateral position. A matched survey alone never supplies the image displacement. The ordinary output is road_fitted.shp.
- TOPOLOGY is the default without an image. It keeps original positions in road_fitted.shp. The separate network can split at corroborated junctions.
- PREVIEW requires explicitly checking Survey preview only without an image. It saves road_preview.shp. The preview blends the two existing line sources and smooths the path. This mode does not observe any pixels. Every changed line and the resulting network require review.

## Install and run

1. Start a full QGIS Desktop installation with Python, GDAL and NumPy. The tested build was 3.40.6 on Linux. Windows and QGIS 4 have not been verified.
2. Close the old plugin window. In Plugins → Manage and Install Plugins → Install from ZIP, select the unopened Nepal_Road_Repair_4.4.0.zip. Install or replace the old version. Restart QGIS after upgrading. Under Installed, enable Nepal Road Repair.
3. Open Plugins → Nepal Road Repair → Nepal Road Repair. Use the GalliMaps tab. It opens by default. You do not need to import layers first.
4. Choose the road .shp under Roads, then the GPS-based highway .shp under Highway survey. Keep matching .shx, .dbf, .prj and, if supplied, .cpg files alongside each. Save and close edits first. File paths may also be dropped into the boxes. If sample_road.shp is selected, the adjacent sample_highway.shp can fill the empty second box.
5. For IMAGE select Road imagery. Use a recent, orthorectified, registered local RGB GeoTIFF licensed for automated feature extraction. Use 8-bit RGB, optional alpha, true 0.01–1 m pixels, ideally 0.3–0.5 m. Include the full approach and exit and at least 30 m context around the corridor. Check registration against independent control before trusting a shift. For road vectors without a highway survey use the separate Satellite AI tab.
6. Choose a writable folder under Save in. Leave OSM blank for the Baitadi pilot. Set Maximum shift to 5.80 m for the baseline. Choose Run repair. The operation runs on this computer without a web request, extra pip install, API key or GPU.
7. Compare the new QGIS layers. Orange is the original network, teal is the fitted road copy and dashed blue is the survey. Pink suggestions are separate overlays. Double-click a review item to zoom. Use Open results to find the new folder. Each run has a unique name.
8. Reopen Review.qgz from the result folder at any time. Use the project bookmarks. The live preview loads the chosen RGB beneath the linework. Re-add your source GeoTIFF after reopening the project. The raster is never copied into the results. Disable the pink suggestions to see the actual gaps. For graph inspection turn off groups 01 and 02, then select one routing network in group 03.

## Result files

- road_fitted.shp (road_preview.shp for PREVIEW) with matching sidecars is the unsplit, same-ID road copy in its original CRS. The DBF is preserved byte for byte. The surveyed highway input remains unchanged.
- road_repair.gpkg has 13 layers plus image_checks in IMAGE mode in the metric analysis CRS. original and survey reproduce both input geometries. matched stores the fitted parents. network is subdivided for routing. Use rr_id for each segment and rr_parent for the original key. rr_from and rr_to store the inferred graph nodes. rr_m stores metric length. Source attributes including route flags, names, timestamps and old costs are retained. Recompute operational costs before deployment.
- bridge_test includes provisional links only if supported by the checks below. Its extra edges have rr_action = TRIAL_ONLY and no commercial ID. Only this scenario assumes a two-way bridge. Never use the trial as a production import.
- junctions marks split, grade-protected and unresolved sites. link_review contains possible omissions and continuations. offsets marks runs of three or more consecutive road samples over 8 m away from the survey. open_ends lists degree-one nodes. A sample edge, driveway or closure may legitimately end.
- controls and route_checks record selected directional distance comparisons before and after the bridge scenario. Unreachable routes have null geometries. scan_before and scan_after are separate topology diagnostics. Confirm any trim, extension, unverified crossing or approach manually using the Input and checks workflow.
- In IMAGE, inspect image_audit.csv for per-road decisions. image_checks in the GeoPackage and CSV places samples on the input road, including the transitions and approaches. chain_m starts at that feature’s first vertex. peak_at_m is the candidate displacement to the right of travel. half_m is a tested half-width proxy. Scores and widths are meaningful only with evidence. Inspect the final vector directly. Station coverage does not certify the pavement footprint between observations. The window shows representative warnings at up to one per 60 m per type and road. The full checks are in the files.
- SUPPORTED indicates a moved interior with two-sided evidence. TRANSITION denotes tapering or short gaps. CENTRE indicates a detected peak without an applied shift at that sample. RIVAL means a competing peak beyond the edit limit. WEAK, PIN and NO_COVER identify uncertain, protected and uncovered samples. HOLD marks a vetoed proposal. Roads wholly outside the raster or ineligible are listed in the audit, without a point series.
- summary.json records input checksums, counts and median and 95th percentile distances. CSV files in the result folder include alignment decisions, survey stations, per-link summaries and applicable checks. In passes.csv an initial Conflict indicates deferral. See alignment.csv for the final decision. Checks with no rows may omit a CSV.
- An INCOMPLETE.txt marker means a run was interrupted before verification. Discard that output and run again. Keep supporting files together when moving the project.

## What the automatic workflow checks

The road shapefile needs a unique id and a ref field. osm_id is necessary for OSM corroboration. Preserve osm_type, route_moto, bridge, tunnel, access, level and oneway. A missing route_moto field disables the motor simulation. rr_lock=1 withholds a road. Use flat singlepart 2D lines. This workflow infers node IDs from endpoints. Explicit graph node fields belong in the topology workflow. Each input is limited to 20,000 features and 500 km. Choose local extracts.

The highway file needs road_refno or ref. Use link_code for readable link labels. Each route should be a single surveyed carriageway with consistent route codes. Exact end-to-end links merge even if reversed. Branching and closed surveys are rejected. Route codes ignore spaces, hyphens, underscores and case. Separate survey chains with similar scores can be held as ambiguous. A short differently labelled connector is included in diagnostics only when it links two matching ends and follows the same corridor.

The image solver works in projected metres. It reads the whole eligible road at intervals up to 1.65 m. It scores 15 by 5 oriented RGB profiles with a small neural network, then tests balanced pairs of edges at four half-widths from 2 to 5 m. It searches beyond the allowed movement to flag stronger alternatives. Dynamic programming penalises jumps between profiles. It checks separation from other roads, anchors shared vertices, tapers transitions and smooths the XY curve. The final line must pass margin, direction, shape, intersection, endpoint and node checks. Maximum image movement is 2–5.8 m on this tab. The separate Satellite AI tab offers 2–10 m. Scores are heuristic. Roads under trees, parallel terraces, mismatched dates, inaccurate georeferencing and larger errors can defeat these tests. Review all realignments.

Survey preview uses a separate, bounded blend of coherent local displacements, starting at a 46% weight, with a spatial taper and curve smoothing. It rejects steep directional disagreement and limits lateral movement to the configured cap. The curve can still be wrong if either source has a systematic error. Use the two-file preview to guide manual checks only. Survey agreement is measured on the same data that drive this preview.

Automatic splits require an identical source vertex, different OSM way IDs and a common OSM node within 0.10 m. The workflow withholds flagged structures, barriers, access conflicts and ambiguous cases. The built-in public OSM snapshot is limited to the Baitadi pilot. For other areas, select a local uncompressed OSM XML extract (.osm or .xml, up to 80 MiB) with complete nodes, ways and tags. The optional JSON format is the internal three-object snapshot [node coordinates, way records, node tags]. Outside coverage the road fit can still proceed. Unconfirmed junctions stay in review. The tool does not automatically download data.

Bridge trials require two exact loose road ends matched to nodes on one OSM bridge, compatible motor flags and route, no unrelated intersections, and a survey within 6 m along the proposed link. Verify bridge inventory, grade, access, dates, turn restrictions and possible missing records outside the extract before accepting any trial. All other suggested side links and sample continuations are review-only.

The motor test interprets route_moto=1 as eligible, filters basic restrictions and honours oneway. It samples at most 80 original motor nodes. Each corridor uses up to 16 controls including ends, nearest survey link boundaries and eligible bridge ends. Test paths use planar length. Run the production router separately for real turns and costs. If the importer already connects through intermediate vertices, apparent endpoint disconnections can differ from the production graph.

## Data and licensing

Road and survey inputs stay local. Keep the source owner's restrictions with all outputs. The bundled Baitadi snapshot is derived from © OpenStreetMap contributors under ODbL 1.0 via Geofabrik Nepal, 23 December 2026. It contains public way and node data only. OSM and source roads may share lineage. Technical agreement does not establish permission to connect or travel. Carry attribution and applicable database terms forward when reusing results.

https://www.openstreetmap.org/copyright
https://opendatacommons.org/licenses/odbl/1-0/
https://download.geofabrik.de/asia/nepal.html
## Reproducing the two-file checks

Use a standalone QGIS Python process. Supply the ZIP you want to validate, a folder holding the original sample components, and a new output directory. These commands are for developers only.

    python tests/curve_test.py
    python tests/rgb_corridor.py
    python tests/galli_cases.py
    python tests/galli_zip.py /path/to/Nepal_Road_Repair_4.4.0.zip /path/to/input_folder /path/to/new_results

The synthetic tests use a new route ID and reversed survey links, local XML, an unverified junction, locked features, a one-way road, Unicode paths and invalid inputs. The ZIP test uses QGIS's own Python plugin installer and loader in a separate profile with an offscreen Qt interface. It exercises the two original Baitadi shapefiles. No client shapefiles are distributed in this plugin.

## Evidence review

Install the zipped plugin through Plugins > Manage and Install Plugins > Install from ZIP. When upgrading, close old plugin windows first, replace the old version and restart QGIS. Enable Nepal Road Repair and open it from the Plugins menu. Start with a blank project. All calculations run locally. Read the data notice before reusing an example.

1. Open Evidence review. Select North • switchback, click Load demo, then Analyse roads. The demo supplies an RGB satellite image, a matching 2 m road score grid and three OSM edges. Defaults select an RGB adjustment. Double-click BEND to inspect the larger alternative. Check its box to substitute it for RGB on the same edge. A 25 m realignment needs independent verification.
2. Choose Compare routes using the supplied pair, or enter two real routing node IDs. Clear deselects everything. Defaults restores the initial image choices. Save reviewed copy to a fresh GeoPackage. Inspect the orange originals, cyan output, other proposals and their reasons. Results describe the last analysis snapshot. Rerun after changing inputs or settings.
3. Load Araniko • GPS + satellite for actual historical public trace lines, or Araniko • 2016 vs 2026 to include the newer OSM layer for comparison. GPS alternatives are unchecked. There is no guaranteed match between any trace and a vehicle or edge. Never assume GPS and OSM are independent. Examples are for testing only.

### Prepare a local job

Use a singlepart 2D road layer split at real nodes, with a stable unique edge ID and a pair of node ID fields. If both node fields are blank, identical endpoint coordinates imply a junction. Preserve bridge, tunnel, layer, oneway, barrier and access fields. Use rr_lock=1 on sensitive or uncertain edges. The entire selected layer is read, even if some rows are selected. Add one or more evidence sources using Refresh. Data should cover the same area.

* RGB image is a georeferenced local RGB GeoTIFF as specified below. An independent centreline is optional. Bend scores should come from Satellite AI > Scan image only on the same image in a matching analysis CRS. The 2 m grid supports a constrained path around sharp bends and image gap suggestions. The bend search can exceed the regular radius and always requires manual selection.
* GPS lines must be ordered LineStrings or MultiLineStrings. Select tracks for GPX. Supply trip_id across fragments from a single journey, or track_id. Without either, feature IDs are used. Filter by mode, consent, time and accuracy before import. Duplicates can appear under different IDs. The tool rejects exact repeated signatures, jumps over 65 m and records with accuracy_m over 12 m. GPS fits need repeated agreement across adjacent stations. Road evidence is sampled every 4 m. Median absolute deviation and trace counts are exported.
* OSM lines are optional and should be from a separate file or layer. Geometric comparison uses lateral distance and direction without shared IDs. This input contributes to ranks and missing-road leads. It does not automatically copy an external line. For a verified one-to-one reference with shared IDs use the topology tool separately.
* Rank is a heuristic score for ordering proposals. An eligible RGB fit needs rank at least 46, no strong GPS veto and no conflict with higher-ranked selections to be preselected. Missing evidence is not supporting evidence. An entire edge is selected at once. All decisions write to a new file only.

### Inspect the nine output layers

- original and corrected preserve the original fields and add rr_ fields. Join by rr_id. Review rr_action and recompute any external length, speed and routing cost fields after a change.
- proposals contains each alternative, its geometry, method, scores, reason and APPLIED or DEFERRED status. comparison summarises all input edges, including holds. stations records trace and OSM cross-sections. road_hits contains image observations.
- missing_roads contains OSM, GPS or image leads, never inserted links. Crop boundaries, terraces and access roads can all trigger leads. crossings checks node and grade evidence. Use the topology workflow to review and repair verified junctions separately.
- route_checks compares sampled directed paths by planar length, oneway and basic access tags. These are local diagnostics. Turn restrictions, traffic conditions and complete vehicle profiles require your production router. Never publish unverified suggestions.

### Batch processing

Click Batch CSV and choose a manifest and a new output directory. The companion test pack includes jobs.csv. Use local GeoJSON, GeoPackage, GPX or GeoTIFF paths relative to the CSV or absolute. Select vector sublayers with roads.gpkg|layername=roads. Use a simple unique job name containing letters, numbers, underscores or hyphens. Columns are job,roads,image,gps,osm,scores,radius,threshold. Optional key,source,target specify field names. Optional policy=review leaves all proposals unchecked. Default policy exports ordinary qualifying RGB changes only. Keep inputs unchanged during execution. Close database writers before hashing. Inspect batch_N.csv for failures. Only identical jobs with intact saved output and receipts can resume in place.

For a large spatially indexed GeoPackage, the QGIS Python console can generate a grid manifest. Replace paths with local absolute paths and supply real evidence. Run one command at a time.

    from nepal_road_repair import jobs
    jobs.write_grid('/data/roads.gpkg|layername=roads', '/data/grid.csv', osm='/data/osm.gpkg|layername=roads', gps='/data/tracks.gpkg|layername=tracks', metres=4000)
    jobs.run('/data/grid.csv', '/data/first_run')

The grid is indexed in EPSG:32645. Distances use the local analysis CRS. Fill the image and scores columns per tile for satellite jobs. Split dense jobs further. The loader requests an 80 m margin, keeps whole edges and holds lines crossing or within 45 m of a tile boundary. Tile files include duplicate context edges. Merge only approved changed IDs against a versioned source and process seams in overlapping follow-up windows. Recheck graph connectivity after merging. Eight local tiles were exercised. A nationwide run, seam merge and deployment are outside the test.

## Satellite AI

The Satellite AI tab is independent. It ignores the reference selector on the first tab. It uses NumPy and GDAL from a full QGIS installation, with a packaged 1,389-parameter classifier. Code, example imagery and OSM data have separate terms. Read samples/NOTICE.txt. Experimental release for supervised review.

1. Install the unexpanded plugin ZIP in Plugins > Manage and Install Plugins > Install from ZIP. Restart QGIS after replacing a previous version. Enable Nepal Road Repair. Start a blank project. Open Plugins > Nepal Road Repair > Nepal Road Repair > Satellite AI.
2. Click Load satellite demo. This is a 2015 satellite crop in hills east of Kathmandu and a 2026 OSM extract. It is deliberately historical. No corrections should be uploaded from this exercise.
3. Optional Scan image only reads the local raster without using any lines. Select a fresh .tif path. Each 2 m cell stores the maximum model score over eight orientations multiplied by 100. An angle is valid if its complete strip has coverage. Cells with fewer than four valid directions have value 255. The orange overlay shows stronger responses. Hide this layer to inspect the image. It will also respond to thin buildings, terraces, rivers and shadows. Use crops of up to 5 km².
4. Click Detect & align at a 6 m radius and 0.60 threshold. The North demo offers 1 of 3 roads and 164 image hits on the tested stack. Double-click a row to flash the proposed geometry. The strongest shift sets the zoom centre. Untick any edge to leave the full original shape intact. Press Save aligned copy and pick a new .gpkg. Preview and export refer to the last scanned snapshot. Rescan after any source or settings change.
5. The new group compares cyan corrected lines with orange originals. Enable road_hits to see model evidence or open ai_audit. Keep source layers untouched. Validate all changes against independent evidence before deployment.

### Own data

Load an 8-bit RGB GeoTIFF in the project. Use a local file with a true affine transform, correct CRS and 0.01–1 m pixels. A fourth band is allowed only for alpha. Convert raw high-bit imagery to balanced RGB first. The plugin reads the file directly and ignores QGIS display styles. Use recent orthorectified imagery you are allowed to process. Use surveyed points or reliable independent features to verify registration first. A common shift across multiple roads can indicate an offset in the image. Stop and rectify the imagery before fitting vectors. Low-resolution imagery cannot be made suitable by upsampling. Run on small local road extracts with neighbouring roads included. The code caps a run at 20,000 edges and 500 km. It does not use selection-only mode.

For the line layer follow the topology input requirements below. Map the ID fields on Satellite AI. Export a singlepart 2D copy, split at true routing nodes, preserve grade, access and bridge attributes, and lock sensitive features using rr_lock=1. Inferred nodes use exact endpoint XY rounded to micrometres. Several coincident nodes may need distinct explicit IDs. Tag limitations can defeat the guards.

### Reading the output

- original and corrected hold the complete selected layer snapshot in a local metric CRS. Match rr_id. Endpoints and node IDs stay fixed. rr_action=IMAGE_FIT identifies an applied geometric change. rr_m is recomputed planar length. Recompute production cost attributes separately.
- ai_audit holds original geometries with decisions APPLIED, DECLINED, HOLD, REVIEW or KEEP. A HOLD is ineligible, a REVIEW failed a check and a KEEP had no qualifying displacement. Unchecked ADJUST rows are DECLINED. Peak and span describe candidates even for declined or vetoed changes. span_m is the approximate length of stations with shift at least 0.5 m. support_m is the approximate length with confident unambiguous support. score_in and score_out are means of strip responses at moved stations on the original and interpolated proposed offsets. Zero values on rows with no candidate are placeholders. No score is a probability of ground accuracy.
- road_hits contains thresholded path samples on a grid spaced up to 1.65 m apart. ai_score combines the learned response with paired-edge support. right_m is signed to the right of travel. proposed indicates participation in a candidate moved span. applied means that span was accepted. Hits precede smoothing and endpoint tapering and need not coincide with the output vertices.
- An image alignment cannot resolve grade, traffic legality, topology, new roads, cloud cover or image registration by itself. Never turn image-only scores directly into routing edges.

### Model and algorithm

For each road sample, view the surrounding image along the local tangent and evaluate lateral offsets up to the configured radius at about 0.5 m spacing. Each oriented strip has 15 cross-road positions and 5 along-road samples. A 46 → 24 → 10 → 1 ReLU multilayer perceptron with sigmoid output uses intensity contrast, local texture, green excess and symmetry. The inference engine averages the two transverse views and combines this response with paired margins at four road widths for alignment. It masks missing coverage and rejects extremely dark, saturated or low-contrast responses. A dynamic programming path penalises drift and sudden lateral jumps. Consecutive evidence and a competing-peak test select runs. The fit smooths and tapers candidate offsets, avoids many adjacent roads and acute bends, and checks length, simplicity, direction and changed intersections. No deep-learning runtime, network service, paid API, reference line or GPU is required.

Weights were learned from hand-marked tracks and backgrounds on a Bandipur drone image, RGB augmentation and simulated road profiles. No evaluation satellite pixels or checkpoint coordinates were fed to training. Engineering thresholds were explored on the development crops. The OSM image crops and checkpoint outcomes were examined during development, so these are diagnostic results. The training script and site data are in the companion research ZIP. Generalisation to other sensors and dates remains uncertain.

## Topology workflow from version 1


1. Keep the plugin ZIP intact. In QGIS use Plugins > Manage and Install Plugins > Install from ZIP. Browse to the downloaded plugin ZIP and install. Review any code trust notice. In Installed, check Nepal Road Repair.
2. Start a blank project. Choose Plugins > Nepal Road Repair > Nepal Road Repair or the road icon on the toolbar.
3. Keep Pipal Bhanjyan and Use practice faults + reference selected. Click Load sample. The practice copy has 314 edges and one paired reference. The companion unmodified OSM sample has 313 edges.
4. Leave the example values of 6, 2 and 8 metres and leave the optional end inventory off. Click Scan roads. Expect eight findings, five selected. A temporary preview layer is added. The dialogue can be moved aside. Double-click a row to inspect its location. Use the filter to find OFFSET.
5. Click Save repaired copy and select a NEW .gpkg filename in a writable directory. The expected output has five applied repairs, 315 corrected segments and two findings after rechecking. Save the QGIS project separately if desired.
6. In Layers, hide sample layers. Toggle original and corrected. Display audit to see every decision. Display remaining for the post-repair scan. Remove the result group to return to the source. Previous source layers were not edited.
7. Uncheck the practice option and load each area again for unmodified OSM geometry. These data have no independent reference. Their flags are review leads only. To see separated levels, use the fully synthetic Junction lab and inspect E3 and E4. Their new shared node differs from the surface road node at the same XY.
8. Disable or uninstall from the Installed tab of QGIS Plugin Manager. Exported files stay on disk. A project that points into the plugin samples needs those data to stay installed. Copy sample files to a separate directory if long-term project portability is required.

## Source contract

Use a local, complete network extract. One physical edge per 2D LineString. The whole layer is read, including unselected features. A single-part MultiLineString is accepted. Explode true multipart features and remap IDs first. Z or M features, empty or invalid lines, duplicate edge keys and missing selected node IDs are refused. Self-crossing lines are review cases. If a file contains both directions of an edge as separate overlapping arcs, first create a physical-edge view and keep a separate direction mapping.

Choose fields in the dialog. Common edge_id/src/dst, source/target and rr_id/rr_from/rr_to names are detected. Node IDs must agree with the first and last vertex order. Set both node selectors to infer from XY if they do not exist. This fallback uses endpoint coordinates rounded to six decimal places in a projected CRS. It cannot prove grade separation or recover a missing routing table. Feature ID fallback is temporary, so use stable keys whenever possible. A paired reference requires a unique key. Use line segments that are already split at real network nodes. Load proper OSM node topology rather than blindly splitting every planimetric crossing.

Checks use a local metric coordinate system. Geographic and EPSG:3857 sources use UTM based on the layer centre. Other projected metre inputs retain their CRS. The GeoPackage records this analysis CRS. Use small overlapping tiles for a country-scale workflow and full network context for connectivity. Inspect crop edges. This is an in-memory interactive tool. A whole-country production ETL and turn-aware router are outside this plugin.

The optional reference is a 2D line layer of independently trusted, matching road segments. Each ID must appear exactly once and match a road. Subsets are supported. An alert uses discrete bidirectional Hausdorff distance densified at 0.2 of each source segment. The automatic fit copies the reference interior, orients the line and locks both current endpoints. It requires ends already within min(0.5 m, alert), length ratio from 0.75 to 1.30, displacement within the user cap, simple geometry, no new or lost crossings and no protected features. Locked mismatches need review. The paired topology tool does not read imagery. Use Evidence review for imagery and GPS tracks.

## Decisions and safety

The example gap radius is a search bound. It is not a network snapping tolerance. A 1 mm numerical check is used for coincidence. Optional fields are case-insensitive. Normalise source tags before analysis. Unknown data is never affirmative evidence.

- NODE_DRIFT moves one endpoint toward at least two agreeing observations of the same ID within the search radius and below 35% of edge length. Grade, shape and crossing checks apply.
- LEVEL_NODE checks for multiple levels at a shared node. Automatic separation needs exactly four distinct eligible edges in two straight-through pairs at a clear angle, one continuous tagged bridge or tunnel pair at a different level, and one surface pair. The structure gets a new node ID at unchanged XY. Remaining mixed nodes need review. A bridge endpoint is allowed to meet its approach.
- UNDERSHOOT extends a dangling end to a unique compatible target. It must point toward that target. A cut in a target line must avoid very short fragments. Near-parallel, ambiguous and guarded cases become NEAR_END. An existing path within 250 m to a target endpoint can block a shortcut.
- OVERSHOOT trims a single short dangling tail beyond a crossing and splits the confirmed road. A real driveway must be preserved. T_JUNCTION and CROSSING create shared nodes and split the needed edges. ID_BREAK resolves a disconnected coincident endpoint. A crossing in plan is insufficient evidence by itself.
- These connection actions require a checked Verify row unless the relevant dangling edge is explicitly approved by rr_join=yes, or both edges carry that flag for an interior X crossing. It is a whole-edge flag. Use only on isolated, fully verified candidates. Never set this field across the network. Stage gaps / tails checks eligible visible gap and tail candidates for a supervised batch. Hidden selections persist. Auto only restores the suggested set, Clear removes all checks. Locked rows cannot be applied. A manually selected batch requires confirmation.
- Guard fields are bridge, tunnel, layer or level, barrier, access, motor_vehicle, motorcar, highway, junction, covered, ford, boundary, locked and rr_lock. Tag rr_lock=yes to withhold a road. If a fence exists only as a separate map feature, annotate its affected roads. The tool has no barrier-layer input. A level value is relative vertical order, not altitude. It is not a legal-turn field.
- ISLAND marks a component outside the largest undirected component, suppressing components explicitly marked at the boundary. OVERLAP and SELF_CROSS are review-only. Optional END enumerates isolated ends without nearby candidates. Count reductions do not establish better routing.

## Output and reruns

The new GeoPackage contains original, corrected, audit and remaining. Review snapshots come from the last scan. If data has changed, scan again. Each export starts from the same scan, never from a previous export. To run another pass choose corrected and its rr_ fields. Disable the previous reference if its key set no longer matches. Recheck linear references and re-pair split edges.

Use rr_id, rr_from, rr_to, rr_m, rr_parent and rr_action as the authoritative output. Old fields such as edge_id, src and dst remain provenance and may repeat after splits. The old rr_join field is renamed orig_rr_join for single-pass approval. New child keys use suffixes and new nodes have local IDs. They are staging keys, not IDs issued by your production database. Reconcile turn relations, address interpolation, one-ways, lane/access restrictions and time-dependent costs downstream. Costs are not recalculated except planar length. Do not merge by XY after separating a bridge.

The audit point records issue, affected IDs, metric in metres when relevant, proposed action, decision policy, result and reason. Missing distance is intentional for a purely topological finding. Conflicting changes that touch the same edge or interact with an earlier edit are deferred. Rejected denotes an unsafe result geometry. After applying a patch, test both required and forbidden movements with your actual router and restore the previous release if a control fails.

## Reproduction

From the unpacked plugin folder in a QGIS-configured shell, run the following. These test commands are optional. End users need no terminal.

    python tests/vision_regression.py
    python tests/regression.py
    python tests/random_trials.py
    python tests/multisource.py
    python tests/plugin_smoke.py /absolute/path/to/Nepal_Road_Repair_4.4.0.zip

The last test uses QGIS's Python plugin installer modules. Ensure the QGIS installation's python directory is on PYTHONPATH. Use a standalone test process, never the interactive QGIS Python console. The GUI test uses the real QGIS plugin loader and map canvas with a minimal host interface. In headless Linux use QT_QPA_PLATFORM=offscreen. Run regression.py with an empty output directory argument to retain the GeoPackages.

The optional extract_osm.py regeneration utility requires the external osmium Python package and the original Geofabrik PBF. This is not required to run the plugin. The plugin includes all four prepared samples. Fixed exercises are deliberately constructed, selected examples for testing expected repairs. Random trials inject one fault at a time into a fresh real extract. The original geometry is the control. Neither test validates the physical accuracy of OSM, the GalliMaps graph or legal travel.

## Troubleshooting

If the plugin is absent, check the Installed and Invalid tabs and the QGIS version. Install the plugin ZIP, not the results ZIP. Check View > Panels > Log Messages for a traceback. For invalid layers, inspect CRS and node fields, save any edits and use Refresh layers. For no flags, check selected inputs, metric thresholds, graph node IDs and reference coverage. Do not increase the radius to force a result. If output exists, select a fresh filename. Do not use a layer currently being edited as a reference.
