# CHANGELOG

This is the changelog of a fork of [Memory Layer Saver](https://github.com/YoannQDQ/qgis-memory-layer-saver). Versions up to 6.0.1 are the original project,
and all issue numbers below refer to its issue tracker.

## [6.2.5] - 2026-12-25
- Memory layers in which an edit left a geometry of another type than the layer's (for example a geometry collection in
  a polygon layer) are loaded completely again. Before, that feature and everything after it stayed empty. Projects
  already saved this way load correctly too
- A separate `.mldata` file that could not be loaded completely is no longer overwritten without a question after a copy
  of the project was saved, for example by an autosave plugin
- "Restore layers from file" also restores tables without geometry. They came back as invalid, empty layers

## [6.2.4] - 2026-12-24
Data safety:
- With "Embed mldata file" turned off, projects with embedded data opened with empty memory layers. The data is now
  read from wherever it is
- After switching to a separate file, the project kept its outdated embedded data, which was loaded instead of the file
  with the default settings. It now leaves the project on save. If it differs from the separate file and it is not
  known which one is right, a warning is shown and it is kept in a `.embedded.bak` file
- With separate files, "Save as" over another project kept the data of that other project, so layers were lost
- Enabling the plugin while a project is open now loads its memory layers. They stayed empty, and saving after
  editing one of them erased the data of the others
- A layer included again with the `SaveMemoryProvider` property had its later edits ignored by the save, and QGIS did
  not warn on exit about a layer excluded after it was added
- Data which could not be loaded is no longer replaced when it cannot be kept aside first
- A field of a type the memory provider does not support no longer makes the rest of the file unreadable
- A layer whose filter hides everything could be loaded a second time, which duplicated its features
- "Always v2" no longer makes the save fail in QGIS 3 for layers with geometry fields

Tools:
- Converting a filtered temporary layer dropped the features hidden by its filter. All are now converted, and the
  filter and visibility are kept. A layer which cannot be converted completely is left as it is
- The GeoPackage export refuses to replace a file used by the project, asks before replacing a file when the extension
  was left out, and reports each layer it could not export when several have the same name
- Restoring from a file which is not a valid archive shows a message instead of a Python error

## [6.2.3] - 2026-11-09
- The memory layer information no longer outgrows the screen: it is a table which scrolls, with the number of
  features, the size each layer adds to the saved project, the number of fields, the geometry type and the group of
  each layer. Every column can be sorted, numbers and sizes by their value. The total is shown above it

## [6.2.2] - 2026-11-09
Data safety:
- Files holding values Qt cannot store can be loaded again. Qt writes such values without any error, as their type
  only: reading stopped there, and in a v2 file every layer after it stayed empty. Unset attribute values
  (`QgsUnsetAttributeValue`, left by some edits), intervals, CRSs and points are now read as NULL, also inside lists
- Such values are never written again: unset values are saved as NULL, and any other value Qt cannot store stops
  the save with the layer and field named, keeping the previous data
- A feature the memory provider refuses while loading no longer loses the features after it: they are all loaded,
  the refused one with its incompatible values left NULL. The load is reported as failed, so the file is not
  replaced without asking. The ids of the other features are kept in v3 files

Releases are now published automatically, after the tests pass, when a new version reaches the master branch.

## [6.2.1] - 2026-11-01
GeoPackage export:
- Layers with a field named `fid` now export whatever it holds: duplicates, empty values, text or decimals. It stays
  a regular column with its values, next to a separate key column. Empty values were silently replaced
- Fields named `geom`, or with names which only differ by case, no longer make the export fail
- A failed export no longer leaves an incomplete table behind, and a layer is only switched to a complete one
- Choice between one GeoPackage and one file per layer. File names are made safe, and existing files are not replaced
- The dialog no longer outgrows the screen when there are errors: the complete errors are in its details

## [6.2.0] - 2026-11-01
- New plugin ID, `MemoryLayerSaverDanzig`. The plugin had the same ID as the original one, so QGIS merged the two
  into a single entry when plugin repositories offered both. Existing projects and settings keep working. To upgrade
  from an earlier version of this fork, uninstall it first
- While the original plugin is active, this fork does nothing and offers to disable it, as both work on the same data

## [6.1.1] - 2026-11-01
- Make clear this is a fork: name, description, authors, About dialog and README
- All links now point to the fork

## [6.1.0] - 2026-11-01
### Data safety
- Writing is atomic: a failed save leaves the previous file untouched, and is reported
- Truncated or corrupt files are detected instead of silently leaving layers empty
- After a failed load, the file is only overwritten if the user confirms it, and is kept aside (`.failed-load.bak`)
- The user is asked before empty layers replace features
- New setting to keep the previous data in a `.bak` file (off by default, as it doubles the space taken in the project)
- Fixes issue #13 - Fields of length or precision above 32767, and user type fields on Qt6, no longer break the save
- Saving is no longer affected by edit sessions: only committed data is saved. This fixes filtered layers in edit mode
  losing the hidden features, uncommitted deletions being saved, and uncommitted field deletions erasing their values
- Saving no longer resets the filter of layers, so it does not trigger repaints nor signals
- Datetimes with an offset or in UTC no longer move to another instant (v2 files keep the instant, v3 files also the offset)
- Values of geometry fields are kept (in v3 files)
### Change detection
- Filter changes, field renames, storage mode changes and most data provider edits now cause a rewrite
- New setting to rewrite on every save, for scripts changing only attribute values through the data provider
### File format
- New v3 format: per-layer size so that a damaged layer does not affect the others, int32 sizes, field subtypes,
  feature ids, datetime offsets, layer name, CRS and geometry type, plugin version. v2 stays the default: v3 is only
  used for layers which v2 cannot store, or on request. All formats stay readable
- Field subtypes of list fields are restored from v2 files
- Issue #14 - Warn when a separate .mldata file is more recent than the data embedded in the project, and tell
  when a file requires a newer plugin version
### Features
- Issue #18 - The warning of QGIS on exit is no longer disabled globally, so it stays on for what is not saved:
  temporary file outputs of algorithms, and memory layers excluded from saving. They are also pointed out on project save
- Convert temporary file layers to memory layers
- Issue #11 - Export all memory layers to a GeoPackage, and optionally switch the project to it
- Issue #15 - Restore layers from a .mldata or .bak file or a project archive, including damaged ones
- Progress in the task manager when saving or loading large layers
- Saving is about 1.4 times faster
### Fixes
- Fix the 'Report issues' link in the about dialog
- Unloading the plugin no longer leaves the instance connected to the project, nor the menu behind
- Projects without memory layers no longer get an empty attachment
- The project shrinks when layers leave it, and what older versions left behind is cleaned up on save. With backups
  on, data of deleted layers stays in the backup until the next rewrite
- The settings dialog has a parent and a title, and its typo is fixed

## [6.0.1] - 2026-03-03
- QGIS4 Compatibility

## [6.0.0] - 2025-06-14
- Qt6 Compatibility

## [5.0.2] - 2024-01-27
- Fixes issue #16 - Corrupted mldata when making layer permanent

## [5.0.1] - 2023-07-10
- Fixes issue #12 - Qgis.versionInt() unavailable for QGIS < 3.12

## [5.0.0] - 2023-06-07
- Do not rewrite the memory layers if they have not changed
- Fixes issue #9 - Embbed the mldata file in the project (requires QGIS >= 3.22)
- Add about dialog

## [4.0.4] - 2018-10-22
- Enhancement from fuzzysolutions to improve speed of saving

## [4.0.3] - 2018-09-12
- Disable scratch layer not saved warning when MemoryLayerSaver plugin is installed

## [4.0.2] - 2018-08-04
- Fixes issue #6 - exception thrown by redundant debugging code

## [4.0.1] - 2018-02-11
- Tidying up code

## [4.0] - 2018-02-03
- QGIS3 implementation
