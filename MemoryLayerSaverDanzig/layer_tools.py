"""Ways out of memory layers: GeoPackage export, conversion of temporary files, recovery of mldata files"""

import re
import zipfile
from pathlib import Path

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsFeatureRequest,
    QgsProject,
    QgsProviderConnectionException,
    QgsProviderRegistry,
    QgsVectorFileWriter,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QFile, Qt
from qgis.PyQt.QtGui import QGuiApplication
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)
from qgis.PyQt.QtXml import QDomDocument

from .reader import Reader, wkb_type_name
from .settings import Settings
from .toolbox import log_warning, total_features, unfiltered_provider

RESERVED_FILE_NAME = re.compile(r"CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]", re.IGNORECASE)
MAX_ERROR_LENGTH = 100
MAX_ERRORS_SHOWN = 5


def safe_name(name):
    """A layer name made safe for a file name, keeping accented letters"""
    base = re.sub(r"[^\w-]+", "_", name).strip("_-")[:100].rstrip("_-") or "layer"
    return f"{base}_layer" if RESERVED_FILE_NAME.fullmatch(base) else base


def unique_table_name(name, used):
    base = safe_name(name).replace("-", "_")
    # These prefixes are reserved by the GeoPackage format
    if base.lower().startswith(("gpkg_", "rtree_", "sqlite_")):
        base = f"layer_{base}"
    candidate = base
    index = 1
    while candidate.lower() in used:
        index += 1
        candidate = f"{base}_{index}"
    used.add(candidate.lower())
    return candidate


def unique_file_path(folder, name):
    """A path in folder which does not exist yet, based on the name of a layer"""
    base = safe_name(name)
    candidate = Path(folder) / f"{base}.gpkg"
    index = 1
    while candidate.exists():
        index += 1
        candidate = Path(folder) / f"{base}_{index}.gpkg"
    return str(candidate)


def unique_column_name(wanted, used):
    candidate = wanted
    index = 1
    while candidate.lower() in used:
        index += 1
        candidate = f"{wanted}_{index}"
    return candidate


def geopackage_options(layer, table, overwrite_file):
    """Writer options keeping all attributes of a layer, whatever the names of its fields"""
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = table
    options.actionOnExistingFile = (
        QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteFile
        if overwrite_file
        else QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    )

    # Column names are not case sensitive in a GeoPackage
    names = []
    used = set()
    for field in layer.fields():
        name = unique_column_name(field.name(), used)
        used.add(name.lower())
        names.append(name)
    options.attributes = list(range(len(names)))
    options.attributesExportNames = names

    # A field named fid would become the primary key, so it would have to hold unique integers. It stays
    # a regular column with its values, next to a key column of its own. The same goes for the geometry column.
    layer_options = []
    if "fid" in used:
        layer_options.append("FID=" + unique_column_name("gpkg_fid", used))
    if "geom" in used:
        layer_options.append("GEOMETRY_NAME=" + unique_column_name("geometry", used))
    options.layerOptions = layer_options
    return options


def discard_table(path, table, whole_file):
    """Remove what a failed export left behind"""
    try:
        if whole_file:
            QFile.remove(path)
        else:
            QgsProviderRegistry.instance().providerMetadata("ogr").createConnection(path, {}).dropVectorTable("", table)
    except QgsProviderConnectionException as e:
        log_warning(f"Cannot remove the incomplete table {table} from {path}: {e}")


def add_error(errors, layer, error):
    """Several layers can have the same name, and each error has to be reported"""
    name = layer.name()
    index = 1
    while name in errors:
        index += 1
        name = f"{layer.name()} ({index})"
    errors[name] = error


def project_uses_file(path):
    """Whether a layer of the project reads from a file, which cannot be replaced then"""
    target = Path(path)
    if not target.exists():
        return False
    for layer in QgsProject.instance().mapLayers().values():
        source = QgsProviderRegistry.instance().decodeUri(layer.providerType(), layer.source()).get("path")
        try:
            if source and target.samefile(source):
                return True
        except (OSError, ValueError):  # not a file
            continue
    return False


def export_layer(layer, path, table, overwrite_file):
    """Export the whole content of a layer, whatever its filter. Returns the error, if any."""
    context = QgsProject.instance().transformContext()
    options = geopackage_options(layer, table, overwrite_file)
    with unfiltered_provider(layer):
        expected = layer.dataProvider().featureCount()
        result = QgsVectorFileWriter.writeAsVectorFormatV3(layer, path, context, options)
    if result[0] == QgsVectorFileWriter.WriterError.NoError:
        written = QgsVectorLayer(f"{path}|layername={table}", "check", "ogr")
        count = written.featureCount() if written.isValid() else -1
        del written
        if count == expected:
            return ""
        error = f"{count} of {expected} features were written"
    else:
        error = result[1]
    log_warning(f"Cannot export layer {layer.name()} to {path}: {error}")
    return error


def export_to_geopackage(layers, path):
    """Export layers to the tables of a single GeoPackage, replacing the file.

    Returns the {layer: (path, table)} of the exported layers, and the {layer name: reason} of the others."""
    exported = {}
    errors = {}
    used = set()
    for layer in layers:
        if layer.isEditable():
            add_error(errors, layer, "the layer is being edited")
            continue
        table = unique_table_name(layer.name(), used)
        error = export_layer(layer, path, table, not exported)
        if error:
            add_error(errors, layer, error)
            discard_table(path, table, not exported)
        else:
            exported[layer] = (path, table)
    return exported, errors


def export_to_separate_geopackages(layers, folder):
    """Export each layer to a GeoPackage of its own in a folder, leaving the existing files alone.

    Returns the {layer: (path, table)} of the exported layers, and the {layer name: reason} of the others."""
    exported = {}
    errors = {}
    for layer in layers:
        if layer.isEditable():
            add_error(errors, layer, "the layer is being edited")
            continue
        path = unique_file_path(folder, layer.name())
        table = unique_table_name(layer.name(), set())
        error = export_layer(layer, path, table, True)
        if error:
            add_error(errors, layer, error)
            discard_table(path, table, True)
        else:
            exported[layer] = (path, table)
    return exported, errors


def short_error(error):
    """Writers report the same error for each feature: only keep the first one, and how many there are"""
    lines = [line.strip() for line in error.splitlines() if line.strip()]
    if not lines:
        return ""
    if lines[0].endswith(":") and len(lines) > 1:
        lines = lines[1:]
    text = lines[0] if len(lines[0]) <= MAX_ERROR_LENGTH else lines[0][:MAX_ERROR_LENGTH] + "..."
    return f"{text} ({len(lines)} times)" if len(lines) > 1 else text


def export_errors_summary(errors):
    """A few lines about the layers which were not exported, for a dialog which has to fit the screen"""
    lines = [f"{name}: {short_error(error)}" for name, error in list(errors.items())[:MAX_ERRORS_SHOWN]]
    if len(errors) > MAX_ERRORS_SHOWN:
        lines.append(f"... and {len(errors) - MAX_ERRORS_SHOWN} more")
    return "\n".join(lines)


def export_errors_details(errors):
    return "\n\n".join(f"{name}:\n{error}" for name, error in errors.items())


def switch_to_geopackage(exported):
    """Make exported layers read from their GeoPackage, keeping their style and filter"""
    for layer, (path, table) in exported.items():
        subset = layer.subsetString()
        layer.setDataSource(f"{path}|layername={table}", layer.name(), "ogr")
        if subset and not layer.setSubsetString(subset):
            log_warning(f"Cannot apply the filter of layer {layer.name()} to its GeoPackage table: {subset}")


def temporary_file_layers():
    """Vector layers stored in a temporary folder, for instance the outputs of GDAL or GRASS algorithms"""
    return [
        layer
        for layer in QgsProject.instance().mapLayers().values()
        if layer.isTemporary() and isinstance(layer, QgsVectorLayer) and not Settings.is_memory_layer(layer)
    ]


def convert_to_memory_layer(layer):
    """Replace a layer with a memory layer holding its features, at the same place in the layer tree"""
    project = QgsProject.instance()
    subset = layer.subsetString()
    # The original leaves the project: the features its filter hides have to be converted too
    expected = -1 if layer.isEditable() else total_features(layer)
    with unfiltered_provider(layer):
        memory_layer = layer.materialize(QgsFeatureRequest())
    if memory_layer is None or not memory_layer.isValid():
        return None
    if memory_layer.featureCount() < expected:
        log_warning(f"Only {memory_layer.featureCount()} of {expected} features of {layer.name()} can be converted")
        return None
    memory_layer.setName(layer.name())
    style = QDomDocument()
    layer.exportNamedStyle(style)
    memory_layer.importNamedStyle(style)
    if subset and not memory_layer.setSubsetString(subset):
        log_warning(f"Cannot apply the filter of layer {layer.name()} to its memory layer: {subset}")

    root = project.layerTreeRoot()
    node = root.findLayer(layer.id())
    project.addMapLayer(memory_layer, False)
    if node is None:
        root.addLayer(memory_layer)
    else:
        parent = node.parent()
        new_node = parent.insertLayer(parent.children().index(node), memory_layer)
        new_node.setItemVisibilityChecked(node.itemVisibilityChecked())
        new_node.setExpanded(node.isExpanded())
    project.removeMapLayer(layer.id())
    return memory_layer


def mldata_entries(path):
    """Names of the mldata files inside a project archive"""
    with zipfile.ZipFile(path) as archive:
        return [name for name in archive.namelist() if ".mldata" in name or name.endswith("layers.mldata")]


def extract_entry(path, entry, folder):
    with zipfile.ZipFile(path) as archive:
        target = Path(folder) / Path(entry).name
        target.write_bytes(archive.read(entry))
    return str(target)


def restore_layers(path, infos):
    """Add memory layers to the project from the layers of an mldata file described by Reader.scan().

    Returns the added layers. Raises MldataError if a selected layer could only be partially read."""
    project = QgsProject.instance()
    targets = {}
    for info in infos:
        existing = project.mapLayer(info["id"])
        if "crs" in info:
            crs = QgsCoordinateReferenceSystem.fromWkt(info["crs"])
        else:
            # v1 and v2 files do not store the CRS
            crs = existing.crs() if existing is not None else project.crs()
        layer = QgsVectorLayer(wkb_type_name(info.get("wkb_type", 0)), info["name"], "memory")
        layer.setCrs(crs)
        targets[info["id"]] = layer
    added = list(targets.values())
    project.addMapLayers(added)
    try:
        with Reader(path) as reader:
            reader.read_layers(targets)
    finally:
        for layer in added:
            layer.triggerRepaint()
    return added


def fit_to_screen(dialog, width, height):
    """Never larger than 80% of the screen the dialog is on: what does not fit scrolls"""
    screen = dialog.screen() if hasattr(dialog, "screen") else None
    screen = screen or QGuiApplication.primaryScreen()
    if screen is not None:
        available = screen.availableGeometry()
        width = min(width, int(available.width() * 0.8))
        height = min(height, int(available.height() * 0.8))
    dialog.resize(width, height)


def layer_group_path(layer):
    node = QgsProject.instance().layerTreeRoot().findLayer(layer.id())
    names = []
    parent = node.parent() if node else None
    while parent is not None and parent.parent() is not None:
        names.append(parent.name())
        parent = parent.parent()
    return " / ".join(reversed(names))


def human_size(size):
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size} {unit}" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1024
    return ""


class SortableItem(QTableWidgetItem):
    """Sorted by a value of its own, such as a number shown as text"""

    def __init__(self, text, key):
        super().__init__(text)
        self.key = key

    def __lt__(self, other):
        if isinstance(other, SortableItem):
            return self.key < other.key
        return super().__lt__(other)


class LayerInfoDialog(QDialog):
    """The memory layers saved with the project, in a table which scrolls instead of outgrowing the screen.

    sizes gives the bytes each layer takes in the project, None when it cannot be told."""

    COLUMNS = ("Layer", "Features", "Size", "Fields", "Geometry", "Group")

    def __init__(self, layers, sizes, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Memory Layer Saver")
        layout = QVBoxLayout(self)
        total = sum(layer.featureCount() for layer in layers)
        known = [size for size in sizes if size is not None]
        layout.addWidget(
            QLabel(
                self.tr("{0} memory layers, {1} features, about {2}, will be saved with this project:").format(
                    len(layers), total, human_size(sum(known))
                ),
                self,
            )
        )
        self.table = QTableWidget(len(layers), len(self.COLUMNS), self)
        self.table.setHorizontalHeaderLabels([self.tr(c) for c in self.COLUMNS])
        self.table.horizontalHeaderItem(2).setToolTip(
            self.tr("What the layer adds to the saved project. Layers take more memory than this while QGIS runs.")
        )
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        for row, (layer, size) in enumerate(zip(layers, sizes)):
            name = SortableItem(layer.name(), layer.name().casefold())
            # Several layers can have the same name
            name.setToolTip(layer.id())
            group = layer_group_path(layer)
            items = (
                name,
                SortableItem(str(layer.featureCount()), layer.featureCount()),
                SortableItem(human_size(size) if size is not None else "?", size if size is not None else -1),
                SortableItem(str(len(layer.fields())), len(layer.fields())),
                SortableItem(QgsWkbTypes.displayString(layer.wkbType()) or "NoGeometry", int(layer.wkbType())),
                SortableItem(group, group.casefold()),
            )
            for column, item in enumerate(items):
                if column in (1, 2, 3):
                    item.setTextAlignment(right)
                self.table.setItem(row, column, item)
        self.table.resizeColumnsToContents()
        header = self.table.horizontalHeader()
        for column in (0, 5):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
            header.resizeSection(column, min(header.sectionSize(column), 300))
        header.setStretchLastSection(True)
        self.table.setSortingEnabled(True)
        layout.addWidget(self.table)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        rows_height = sum(self.table.rowHeight(row) for row in range(len(layers)))
        columns_width = sum(header.sectionSize(column) for column in range(len(self.COLUMNS)))
        fit_to_screen(self, max(500, columns_width + 60), max(200, rows_height + 140))


class RestoreDialog(QDialog):
    """Show the content of an mldata file and let the user choose the layers to restore"""

    def __init__(self, path, infos, reader_version, parent=None):
        super().__init__(parent)
        self.infos = infos
        self.setWindowTitle(self.tr("Restore layers from file"))
        fit_to_screen(self, 640, 360)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(self.tr("{0} (format v{1})").format(path, reader_version), self))
        self.table = QTableWidget(len(infos), 4, self)
        self.table.setHorizontalHeaderLabels(
            [self.tr("Layer"), self.tr("Features"), self.tr("Fields"), self.tr("Status")]
        )
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        for row, info in enumerate(infos):
            name = QTableWidgetItem(info["name"])
            name.setFlags(name.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            name.setCheckState(Qt.CheckState.Checked)
            self.table.setItem(row, 0, name)
            self.table.setItem(row, 1, QTableWidgetItem(str(info["features"])))
            self.table.setItem(row, 2, QTableWidgetItem(str(len(info.get("fields", [])))))
            status = self.tr("Damaged, partially readable") if info["error"] else self.tr("OK")
            item = QTableWidgetItem(status)
            item.setToolTip(info["error"])
            self.table.setItem(row, 3, item)
        self.table.resizeColumnsToContents()
        layout.addWidget(self.table)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def selected_infos(self):
        return [
            info for row, info in enumerate(self.infos) if self.table.item(row, 0).checkState() == Qt.CheckState.Checked
        ]
