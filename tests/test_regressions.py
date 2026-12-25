"""Regression tests, to run with the Python of a QGIS installation (no display needed):

python-qgis tests/test_regressions.py <dir containing MemoryLayerSaverDanzig> <work dir>
"""

import os
import shutil
import sys
import tempfile
import traceback
import zipfile
from pathlib import Path

PLUGIN_PARENT, WORK = sys.argv[1], Path(sys.argv[2])
WORK.mkdir(parents=True, exist_ok=True)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QGIS_CUSTOM_CONFIG_PATH"] = str(WORK / "profile")

from qgis.PyQt.QtCore import (  # noqa: E402
    QCoreApplication,
    QDataStream,
    QDate,
    QDateTime,
    QDir,
    QEvent,
    QFile,
    QIODevice,
    QMetaType,
    QSettings,
    Qt,
    QTime,
    QTimeZone,
)
from qgis.PyQt.QtWidgets import QFileDialog, QLabel, QMainWindow, QMenu, QMessageBox  # noqa: E402

QSettings.setDefaultFormat(QSettings.Format.IniFormat)
QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(WORK / "settings"))
QCoreApplication.setOrganizationName("MLSTests")
QCoreApplication.setApplicationName("MLSTests")

from qgis.core import (  # noqa: E402
    NULL,
    Qgis,
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsField,
    QgsFields,
    QgsGeometry,
    QgsProject,
    QgsReferencedGeometry,
    QgsSettings,
    QgsVectorFileWriter,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.gui import QgsMessageBar  # noqa: E402

app = QgsApplication([], True)
app.initQgis()
assert "MLSTests" in QgsSettings().fileName(), QgsSettings().fileName()


class RecordingBar(QgsMessageBar):
    def __init__(self, parent):
        super().__init__(parent)
        self.messages = []

    def pushMessage(self, *args):
        self.messages.append(str(args))

    def pushWidget(self, widget, *args):
        self.messages.append(widget.text() if hasattr(widget, "text") else str(widget))
        return widget


class Iface:
    def __init__(self):
        self.win = QMainWindow()
        self.menu = QMenu(self.win)
        self.bar = RecordingBar(self.win)

    def mainWindow(self):
        return self.win

    def pluginMenu(self):
        return self.menu

    def messageBar(self):
        return self.bar


import qgis.utils  # noqa: E402

iface = qgis.utils.iface = Iface()
sys.path.insert(0, PLUGIN_PARENT)

dialogs = []
answer = {"value": QMessageBox.StandardButton.No}


def fake_box(kind):
    def box(*args, **kwargs):
        dialogs.append((kind, str(args[1:])))
        return answer["value"]

    return staticmethod(box)


for kind in ("information", "warning", "critical", "about", "question"):
    setattr(QMessageBox, kind, fake_box(kind))
slot_errors = []
sys.excepthook = lambda t, v, tb: slot_errors.append(f"{t.__name__}: {v}")

from MemoryLayerSaverDanzig import layer_tools, memory_layer_saver  # noqa: E402
from MemoryLayerSaverDanzig.memory_layer_saver import MemoryLayerSaver  # noqa: E402
from MemoryLayerSaverDanzig.mldata import FORMAT_V2, FORMAT_V3, MldataError  # noqa: E402
from MemoryLayerSaverDanzig.reader import Reader  # noqa: E402
from MemoryLayerSaverDanzig.settings import FORMAT_ALWAYS_V2, FORMAT_ALWAYS_V3, FORMAT_AUTO, Settings  # noqa: E402
from MemoryLayerSaverDanzig.settings_dialog import SettingsDialog  # noqa: E402
from MemoryLayerSaverDanzig.writer import Writer  # noqa: E402

proj = QgsProject.instance()
plugin = MemoryLayerSaver()
plugin.initGui()


def layer(name, n, fields="a:integer&field=s:string(20)", add=True):
    lyr = QgsVectorLayer(f"Point?crs=EPSG:4326&field={fields}", name, "memory")
    feats = []
    for i in range(n):
        f = QgsFeature(lyr.fields())
        f.setAttribute(0, i)
        f.setGeometry(QgsGeometry.fromWkt(f"POINT({i} {i})"))
        feats.append(f)
    lyr.dataProvider().addFeatures(feats)
    lyr.updateExtents()
    if add:
        proj.addMapLayer(lyr)
    return lyr


def new_project(name, ext="qgz"):
    d = Path(tempfile.mkdtemp(dir=WORK))
    proj.clear()
    return str(d / f"{name}.{ext}")


def get(name):
    return proj.mapLayersByName(name)[0]


def counts():
    result = {}
    for lyr in proj.mapLayers().values():
        with_filter = lyr.subsetString()
        result[lyr.name()] = lyr.dataProvider().featureCount() if not with_filter else None
    return result


def reopen(path):
    proj.clear()
    assert proj.read(path), proj.error()


def entries(path):
    with zipfile.ZipFile(path) as z:
        return {i.filename: i.file_size for i in z.infolist()}


def entry_bytes(path, suffix="layers.mldata"):
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if name.endswith(suffix):
                return z.read(name)
    return None


def replace_mldata(path, fn):
    tmp = path + ".tmp"
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as dst:
        for i in src.infolist():
            data = src.read(i.filename)
            dst.writestr(i, fn(data) if i.filename.endswith("layers.mldata") else data)
    shutil.move(tmp, path)


def scan_bytes(data):
    p = Path(tempfile.mkdtemp(dir=WORK)) / "scan.mldata"
    p.write_bytes(data)
    with Reader(str(p)) as r:
        return r.version, {i["name"]: i["features"] for i in r.scan()}, list(r.errors)


def edit_add_feature(lyr):
    lyr.startEditing()
    lyr.addFeature(QgsFeature(lyr.fields()))
    assert lyr.commitChanges(), lyr.commitErrors()


tests = []


def test(fn):
    tests.append(fn)
    return fn


@test
def bug1_failed_write_keeps_previous_file():
    new_project("t")
    a, b = layer("A", 5), layer("B", 5)
    f = str(WORK / "direct.mldata")
    with Writer(f) as w:
        w.write_layers([a, b])
    good = Path(f).read_bytes()

    class Boom:
        def id(self):
            return "boom"

        def dataProvider(self):
            raise OSError("simulated")

    try:
        with Writer(f) as w:
            w.write_layers([a, Boom(), b])
        raise AssertionError("should have raised")
    except OSError:
        pass
    assert Path(f).read_bytes() == good


@test
def bug1_failed_save_is_reported_and_stays_pending():
    path = new_project("t")
    layer("A", 5)
    proj.write(path)
    good = entry_bytes(path)
    original = Writer.write_layers
    Writer.write_layers = lambda self, layers: (_ for _ in ()).throw(OSError("disk full"))
    try:
        edit_add_feature(get("A"))
        proj.write(path)
    finally:
        Writer.write_layers = original
    assert entry_bytes(path) == good
    assert plugin.has_modified_layers
    assert any("disk full" in m for m in iface.bar.messages), iface.bar.messages
    assert not slot_errors, slot_errors


@test
def bug2_length_overflow_auto_v3_keeps_everything():
    path = new_project("t")
    layer("A", 5)
    c = layer("C", 5, "t:string(40000)")
    assert c.dataProvider().fields()[0].length() == 40000
    proj.write(path)
    assert not slot_errors, slot_errors
    assert entry_bytes(path)[20:24] == b"\x00\x00\x00\x03"
    reopen(path)
    assert counts() == {"A": 5, "C": 5}
    assert get("C").fields()[0].length() == 40000


@test
def bug2_length_overflow_forced_v2_clamps():
    Settings.set_file_format(FORMAT_ALWAYS_V2)
    path = new_project("t")
    layer("A", 5)
    layer("C", 5, "t:string(40000)")
    proj.write(path)
    assert not slot_errors, slot_errors
    assert entry_bytes(path)[20:24] == b"\x00\x00\x00\x02"
    reopen(path)
    assert counts() == {"A": 5, "C": 5}
    assert get("C").fields()[0].length() == 32767


@test
def bug2_geometry_field_roundtrip():
    """Qt6: overflowed the type id. Qt5: silently lost the values."""
    path = new_project("t")
    g = QgsVectorLayer("Point?crs=EPSG:4326", "G", "memory")
    g.dataProvider().addAttributes([QgsField("g", QMetaType.Type.User, "geometry")])
    g.updateFields()
    f = QgsFeature(g.fields())
    f.setAttributes(
        [QgsReferencedGeometry(QgsGeometry.fromWkt("POINT(1 2)"), QgsCoordinateReferenceSystem("EPSG:4326"))]
    )
    g.dataProvider().addFeatures([f])
    proj.addMapLayer(g)
    proj.write(path)
    assert not slot_errors, slot_errors
    reopen(path)
    value = next(get("G").getFeatures())[0]
    assert get("G").fields()[0].typeName() == "geometry"
    assert isinstance(value, QgsReferencedGeometry), value
    assert value.asWkt() == "Point (1 2)" and value.crs().authid() == "EPSG:4326", value


@test
def bug3_and_4_truncated_file_is_reported_and_protected():
    path = new_project("t")
    layer("A", 50), layer("B", 50), layer("C", 50)
    proj.write(path)
    good = entry_bytes(path)
    half = good[: len(good) // 2]
    replace_mldata(path, lambda d: half)
    reopen(path)
    assert plugin.load_failed
    assert any(k == "warning" for k, _ in dialogs), dialogs
    loaded = sum(lyr.dataProvider().featureCount() for lyr in proj.mapLayers().values())
    assert 0 < loaded < 150

    # no edit: nothing happens, and an edit answered with No keeps the file
    proj.write(path)
    assert entry_bytes(path) == half
    edit_add_feature(next(lyr for lyr in proj.mapLayers().values() if lyr.featureCount()))
    proj.write(path)
    assert entry_bytes(path) == half
    assert plugin.has_modified_layers

    # answering Yes keeps what could not be loaded aside
    answer["value"] = QMessageBox.StandardButton.Yes
    proj.write(path)
    assert not plugin.load_failed
    assert entry_bytes(path) != half
    assert entry_bytes(path, "layers.mldata.failed-load.bak") == half


@test
def bug3_corrupt_magic_and_empty_attachment():
    path = new_project("t")
    layer("A", 5)
    proj.write(path)
    replace_mldata(path, lambda d: b"garbage" * 10)
    reopen(path)
    assert plugin.load_failed
    proj.clear()
    # projects saved by older versions hold an empty attachment: this is not an error
    replace_mldata(path, lambda d: b"")
    dialogs.clear()
    reopen(path)
    assert not plugin.load_failed and not dialogs, dialogs


@test
def bug5_populated_layer_is_skipped_not_fatal():
    new_project("t")
    a, b = layer("A", 5), layer("B", 5)
    f = str(WORK / "b5.mldata")
    with Writer(f) as w:
        w.write_layers([a, b])
    empty = QgsVectorLayer("Point?crs=EPSG:4326", "B2", "memory")
    with Reader(f) as r:
        r.read_layers({a.id(): a, b.id(): empty})
    assert a.featureCount() == 5 and empty.featureCount() == 5


@test
def bug6_filter_change_is_saved():
    path = new_project("t")
    layer("A", 10)
    proj.write(path)
    reopen(path)
    assert not proj.isDirty()
    assert not plugin.has_modified_layers
    get("A").setSubsetString('"a" < 3')
    assert plugin.has_modified_layers
    proj.write(path)
    reopen(path)
    assert get("A").subsetString() == '"a" < 3'
    assert get("A").featureCount() == 3
    get("A").setSubsetString("")
    assert get("A").featureCount() == 10


@test
def bug6_provider_edits_are_detected():
    path = new_project("t")
    layer("A", 3)
    proj.write(path)
    reopen(path)
    a = get("A")
    f = QgsFeature(a.fields())
    f.setGeometry(QgsGeometry.fromWkt("POINT(9 9)"))
    a.dataProvider().addFeatures([f])
    a.dataProvider().addAttributes([QgsField("z", QMetaType.Type.Int)])
    proj.write(path)
    reopen(path)
    assert counts() == {"A": 4}
    assert [x.name() for x in get("A").fields()] == ["a", "s", "z"]


@test
def bug6_value_only_provider_edit_needs_always_rewrite():
    path = new_project("t")
    layer("A", 3)
    proj.write(path)
    reopen(path)
    a = get("A")
    a.dataProvider().changeAttributeValues({1: {0: 42}})
    Settings.set_always_rewrite(True)
    proj.write(path)
    reopen(path)
    assert sorted(f["a"] for f in get("A").getFeatures()) == [1, 2, 42]


@test
def bug6_committed_rename_is_saved():
    path = new_project("t")
    layer("A", 3)
    proj.write(path)
    reopen(path)
    a = get("A")
    a.startEditing()
    a.renameAttribute(0, "renamed")
    assert a.commitChanges()
    assert plugin.has_modified_layers
    proj.write(path)
    reopen(path)
    assert [x.name() for x in get("A").fields()] == ["renamed", "s"]


@test
def bug6_storage_switch_rewrites_stale_file():
    path = new_project("t")
    Settings.set_mldata_embedded(False)
    layer("A", 3)
    proj.write(path)
    Settings.set_mldata_embedded(True)
    edit_add_feature(get("A"))
    proj.write(path)
    dlg = SettingsDialog()
    dlg.checkbox.setChecked(False)
    dlg.accept()
    proj.write(path)
    reopen(path)
    assert counts() == {"A": 4}


@test
def bug6_no_change_means_no_rewrite():
    path = new_project("t")
    a = layer("A", 10)
    a.setSubsetString('"a" < 3')
    proj.write(path)
    reopen(path)
    target = plugin.memory_layer_file()
    stamp = Path(target).stat().st_mtime_ns
    assert not plugin.needs_rewrite(plugin.memory_layers())
    proj.write(path)
    assert Path(plugin.memory_layer_file()).stat().st_mtime_ns == stamp


@test
def bug7_filtered_layer_in_edit_mode_keeps_all_features():
    path = new_project("t")
    a = layer("A", 10)
    a.setSubsetString('"a" < 3')
    a.startEditing()
    seen = []
    a.subsetStringChanged.connect(lambda: seen.append("subset"))
    a.repaintRequested.connect(lambda *x: seen.append("repaint"))
    a.dataChanged.connect(lambda: seen.append("data"))
    proj.write(path)
    assert not seen, seen
    assert a.subsetString() == '"a" < 3' and a.featureCount() == 3
    a.rollBack()
    assert scan_bytes(entry_bytes(path))[1] == {"A": 10}
    reopen(path)
    a = get("A")
    assert a.subsetString() == '"a" < 3'
    a.setSubsetString("")
    assert a.featureCount() == 10


@test
def bug8_only_committed_data_is_saved():
    path = new_project("t")
    layer("A", 5), layer("B", 5)
    proj.write(path)
    reopen(path)
    a = get("A")
    a.startEditing()
    a.deleteFeatures([f.id() for f in a.getFeatures()][:3])
    edit_add_feature(get("B"))
    iface.bar.messages.clear()
    proj.write(path)
    assert any("Uncommitted" in m for m in iface.bar.messages), iface.bar.messages
    a.rollBack()
    reopen(path)
    assert counts() == {"A": 5, "B": 6}


@test
def bug8_uncommitted_field_delete_keeps_values():
    path = new_project("t")
    a = layer("A", 3)
    a.dataProvider().changeAttributeValues({f.id(): {1: "keep"} for f in a.getFeatures()})
    a.startEditing()
    a.deleteAttribute(1)
    proj.write(path)
    a.rollBack()
    reopen(path)
    assert [f["s"] for f in get("A").getFeatures()] == ["keep"] * 3


@test
def bug9_about_link():
    plugin.show_about()
    text = next(t for k, t in dialogs if k == "about")
    assert "/issues/issues" not in text and "/issues>" in text, text
    assert text.count("danzig666/QGIS-MemoryLayerSaver-Plugin") == 3, text
    assert "fork of" in text and text.count("YoannQDQ/qgis-memory-layer-saver") == 1, text


@test
def bug9_no_attachment_without_memory_layers():
    path = new_project("t")
    proj.write(path)
    assert not [e for e in entries(path) if "mldata" in e], entries(path)
    proj.write(path)
    assert not [e for e in entries(path) if "mldata" in e], entries(path)


@test
def bug9_removed_layers_leave_the_file():
    path = new_project("t")
    a = layer("A", 20)
    proj.write(path)
    proj.removeMapLayer(a.id())
    proj.write(path)
    # Deleted layers stay available in the backup for one save, then nothing is left
    assert entry_bytes(path) is None
    assert scan_bytes(entry_bytes(path, ".bak"))[1] == {"A": 20}
    assert not any(k == "warning" for k, _ in dialogs), dialogs
    proj.write(path)
    assert not [e for e in entries(path) if "mldata" in e], entries(path)


def make_permanent(lyr):
    """What the Make Permanent action of QGIS does: write a file, then change the data source"""
    target = str(Path(tempfile.mkdtemp(dir=WORK)) / "moved.gpkg")
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    assert QgsVectorFileWriter.writeAsVectorFormatV3(lyr, target, proj.transformContext(), options)[0] == 0
    lyr.setDataSource(target, lyr.name(), "ogr")
    assert lyr.dataProvider().name() == "ogr"


@test
def moved_layers_leave_no_data_in_the_project():
    path = new_project("t")
    a, b = layer("A", 5000), layer("B", 5000)
    proj.write(path)
    size = os.path.getsize(path)
    make_permanent(a)
    make_permanent(b)
    proj.write(path)
    assert not [e for e in entries(path) if "mldata" in e], entries(path)
    assert os.path.getsize(path) < size / 2, (os.path.getsize(path), size)
    reopen(path)
    assert get("A").featureCount() == 5000 and not plugin.load_failed
    assert not dialogs, dialogs


@test
def partly_moved_layers_leave_only_the_others():
    path = new_project("t")
    a, b = layer("A", 5000), layer("B", 5000)
    proj.write(path)
    edit_add_feature(b)
    proj.write(path)
    assert entry_bytes(path, ".bak") is not None
    size = os.path.getsize(path)
    make_permanent(a)
    proj.write(path)
    assert scan_bytes(entry_bytes(path))[1] == {"B": 5001}
    assert entry_bytes(path, ".bak") is None
    assert os.path.getsize(path) < size / 2, (os.path.getsize(path), size)
    reopen(path)
    assert get("B").featureCount() == 5001
    # Backups come back with the next change
    edit_add_feature(get("B"))
    proj.write(path)
    assert scan_bytes(entry_bytes(path, ".bak"))[1] == {"B": 5001}


@test
def moved_and_deleted_layers_keep_the_backup_of_the_deleted_one():
    path = new_project("t")
    a, b, c = layer("A", 5), layer("B", 5), layer("C", 5)
    proj.write(path)
    make_permanent(a)
    proj.removeMapLayer(b.id())
    proj.write(path)
    assert scan_bytes(entry_bytes(path))[1] == {"C": 5}
    assert scan_bytes(entry_bytes(path, ".bak"))[1] == {"A": 5, "B": 5, "C": 5}


def save_without_plugin(path):
    proj.writeProject.disconnect(plugin.save_data)
    try:
        assert proj.write(path)
    finally:
        proj.writeProject.connect(plugin.save_data)


@test
def stale_data_of_older_versions_is_cleaned_up():
    # What upstream leaves in a project whose last memory layer is gone
    path = new_project("t")
    a = layer("A", 20)
    proj.write(path)
    make_permanent(a)
    save_without_plugin(path)
    assert scan_bytes(entry_bytes(path))[1] == {"A": 20}
    reopen(path)
    assert not plugin.load_failed and not dialogs, dialogs
    proj.write(path)
    assert entry_bytes(path) is None
    assert scan_bytes(entry_bytes(path, ".bak"))[1] == {"A": 20}
    proj.write(path)
    assert not [e for e in entries(path) if "mldata" in e], entries(path)

    # With another layer remaining
    path = new_project("t2")
    a, b = layer("A", 20), layer("B", 3)
    proj.write(path)
    make_permanent(a)
    save_without_plugin(path)
    reopen(path)
    assert get("B").featureCount() == 3
    proj.write(path)
    assert scan_bytes(entry_bytes(path))[1] == {"B": 3}


@test
def nothing_left_with_legacy_storage_and_without_backups():
    Settings.set_mldata_embedded(False)
    path = new_project("t")
    a = layer("A", 5)
    proj.write(path)
    assert Path(path + ".mldata").exists()
    make_permanent(a)
    proj.write(path)
    assert not Path(path + ".mldata").exists() and not Path(path + ".mldata.bak").exists()

    Settings.set_mldata_embedded(True)
    Settings.set_keep_backup(False)
    path = new_project("t2")
    a = layer("A", 5)
    proj.write(path)
    proj.removeMapLayer(a.id())
    proj.write(path)
    assert not [e for e in entries(path) if "mldata" in e], entries(path)


@test
def discarding_data_still_asks_after_a_failed_load():
    path = new_project("t")
    a = layer("A", 50)
    proj.write(path)
    good = entry_bytes(path)
    replace_mldata(path, lambda d: d[: len(d) // 2])
    reopen(path)
    assert plugin.load_failed
    damaged = entry_bytes(path)
    make_permanent(get("A"))
    proj.write(path)
    assert entry_bytes(path) == damaged, "kept when answering No"
    answer["value"] = QMessageBox.StandardButton.Yes
    proj.write(path)
    assert entry_bytes(path) is None
    assert entry_bytes(path, "layers.mldata.failed-load.bak") == damaged
    assert good != damaged


@test
def bug9_unload_disconnects_and_deletes_menu():
    other = MemoryLayerSaver()
    other.initGui()
    menu_count = len(iface.menu.findChildren(QMenu, "memory_layer_saver_menu"))
    other.unload()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert len(iface.menu.findChildren(QMenu, "memory_layer_saver_menu")) == menu_count - 1
    other.has_modified_layers = "sentinel"
    proj.clear()
    assert other.has_modified_layers == "sentinel"


@test
def bug9_settings_dialog():
    received = []
    original = SettingsDialog.__init__

    def spy(self, parent=None):
        received.append(parent)
        original(self, parent)

    import MemoryLayerSaverDanzig.memory_layer_saver as module

    exec_original = SettingsDialog.exec
    SettingsDialog.__init__ = spy
    SettingsDialog.exec = lambda self: self.reject() or 0
    try:
        module.SettingsDialog = SettingsDialog
        plugin.show_settings()
    finally:
        SettingsDialog.__init__ = original
        SettingsDialog.exec = exec_original
    assert received == [iface.win]
    dialog = SettingsDialog()
    assert dialog.checkbox.text() == "Embed mldata file"


def list_fields_layer():
    a = QgsVectorLayer("Point?crs=EPSG:4326", "A", "memory")
    a.dataProvider().addAttributes(
        [
            QgsField("li", QMetaType.Type.QVariantList, "integerlist", 0, 0, "", QMetaType.Type.Int),
            QgsField("ls", QMetaType.Type.QStringList, "stringlist", 0, 0, "", QMetaType.Type.QString),
        ]
    )
    a.updateFields()
    f = QgsFeature(a.fields())
    f.setAttributes([[1, 2, 3], ["x", "y"]])
    a.dataProvider().addFeatures([f])
    proj.addMapLayer(a)
    return a


@test
def bug9_subtype_survives_v2_and_v3():
    for file_format, version in ((FORMAT_AUTO, 2), (FORMAT_ALWAYS_V3, 3)):
        Settings.set_file_format(file_format)
        path = new_project("t")
        list_fields_layer()
        proj.write(path)
        assert entry_bytes(path)[23] == version
        reopen(path)
        a = get("A")
        assert a.fields()[0].subType() == QMetaType.Type.Int, a.fields()[0].subType()
        assert a.fields()[1].subType() == QMetaType.Type.QString
        assert next(a.getFeatures()).attributes() == [[1, 2, 3], ["x", "y"]]


def datetime_layer():
    a = layer("A", 0, "d:datetime")
    values = [
        QDateTime(QDate(2026, 6, 1), QTime(12, 0), QTimeZone(18000)),
        QDateTime(QDate(2026, 6, 1), QTime(12, 0), QTimeZone.utc()),
        QDateTime(QDate(2026, 6, 1), QTime(12, 0)),
    ]
    feats = []
    for value in values:
        f = QgsFeature(a.fields())
        f.setAttributes([value])
        feats.append(f)
    f = QgsFeature(a.fields())
    feats.append(f)
    a.dataProvider().addFeatures(feats)
    return values


@test
def bug9_datetime_instant_in_v2():
    path = new_project("t")
    values = datetime_layer()
    proj.write(path)
    reopen(path)
    after = [f["d"] for f in get("A").getFeatures()]
    assert [x.toMSecsSinceEpoch() for x in after[:3]] == [v.toMSecsSinceEpoch() for v in values]
    assert not after[3] or after[3].isNull()


@test
def bug9_datetime_offset_in_v3():
    Settings.set_file_format(FORMAT_ALWAYS_V3)
    path = new_project("t")
    values = datetime_layer()
    proj.write(path)
    reopen(path)
    after = [f["d"] for f in get("A").getFeatures()]
    assert [x.toMSecsSinceEpoch() for x in after[:3]] == [v.toMSecsSinceEpoch() for v in values]
    assert after[0].offsetFromUtc() == 18000 and after[1].offsetFromUtc() == 0


@test
def bug9_feature_ids_in_v3():
    Settings.set_file_format(FORMAT_ALWAYS_V3)
    path = new_project("t")
    a = layer("A", 5)
    a.dataProvider().deleteFeatures([1, 3])
    before = [(f.id(), f["a"]) for f in a.getFeatures()]
    proj.write(path)
    reopen(path)
    assert [(f.id(), f["a"]) for f in get("A").getFeatures()] == before
    assert get("A").featureCount() == 3


@test
def values_roundtrip_all_types_both_formats():
    fields = "i:integer&field=l:int8&field=d:double&field=s:string&field=b:bool&field=dd:date&field=t:time"
    for file_format in (FORMAT_AUTO, FORMAT_ALWAYS_V3):
        Settings.set_file_format(file_format)
        path = new_project("t")
        a = layer("A", 0, fields)
        f = QgsFeature(a.fields())
        expected = [7, 2**40 + 1, 0.1, "é中", True, QDate(2001, 2, 3), QTime(1, 2, 3, 4)]
        f.setAttributes(expected)
        f.setGeometry(QgsGeometry.fromWkt("POINT(1 2)"))
        nulls = QgsFeature(a.fields())
        a.dataProvider().addFeatures([f, nulls])
        proj.write(path)
        reopen(path)
        got = list(get("A").getFeatures())
        assert got[0].attributes() == expected, got[0].attributes()
        assert got[0].geometry().asWkt() == "Point (1 2)"
        assert all(not v or isinstance(v, QVariantNull) for v in got[1].attributes()) and not got[1].hasGeometry()


try:
    from qgis.PyQt.QtCore import QVariant

    QVariantNull = QVariant
except ImportError:
    QVariantNull = type(None)


@test
def v3_damaged_layer_does_not_affect_the_next_ones():
    Settings.set_file_format(FORMAT_ALWAYS_V3)
    path = new_project("t")
    a, b, c = layer("A", 50), layer("B", 50), layer("C", 50)
    f = str(WORK / "v3.mldata")
    with Writer(f, FORMAT_V3, 3) as w:
        w.write_layers([a, b, c])
    data = bytearray(Path(f).read_bytes())
    # Damage the features of B, enough of them to break the structure and not only a value
    with Reader(f) as r:
        assert r.layer_count == 3
    marker = data.find(b.id().encode("utf-16-be"))
    assert marker > 0
    tail = marker + 2 * len(b.id()) + 8 + 700
    data[tail : tail + 200] = b"\xff" * 200
    Path(f).write_bytes(bytes(data))
    targets = {x.id(): QgsVectorLayer("Point?crs=EPSG:4326", x.name(), "memory") for x in (a, b, c)}
    try:
        with Reader(f) as r:
            r.read_layers(targets)
        raise AssertionError("should have raised")
    except MldataError as e:
        assert b.id() in str(e), e
    assert targets[a.id()].featureCount() == 50
    assert targets[c.id()].featureCount() == 50
    assert targets[b.id()].featureCount() < 50


@test
def v3_truncation_at_layer_boundary_is_detected():
    new_project("t")
    a, b = layer("A", 5), layer("B", 5)
    one, two = str(WORK / "one.mldata"), str(WORK / "two.mldata")
    with Writer(one, FORMAT_V3, 2) as w:
        w.write_layer(a)
    try:
        with Reader(one) as r:
            r.read_layers([QgsVectorLayer("Point", "x", "memory")])
        raise AssertionError("should have raised")
    except MldataError as e:
        assert "2 layers expected" in str(e), e


@test
def future_format_is_refused_and_protected():
    path = new_project("t")
    layer("A", 5)
    proj.write(path)
    future = lambda d: d[:20] + b"\x00\x00\x00\x63" + d[24:]  # noqa: E731
    replace_mldata(path, future)
    reopen(path)
    assert plugin.load_failed
    assert any("update the plugin" in t for _k, t in dialogs), dialogs


@test
def v1_file_is_still_readable():
    new_project("t")
    a = layer("A", 0)
    f = str(WORK / "v1.mldata")
    qf = QFile(f)
    qf.open(QIODevice.OpenModeFlag.WriteOnly)
    ds = QDataStream(qf)
    ds.setVersion(QDataStream.Version.Qt_4_5)
    ds.writeRawData(b"QGis.MemoryLayerData")
    ds.writeUInt32(1)
    ds.writeQString(a.id())
    ds.writeInt16(1)
    ds.writeQString("n")
    ds.writeInt16(int(QMetaType.Type.Int))
    ds.writeQString("integer")
    ds.writeInt16(0)
    ds.writeInt16(0)
    ds.writeQString("")
    wkb = QgsGeometry.fromWkt("POINT(3 4)").asWkb()
    for value in (11, 22):
        ds.writeBool(True)
        ds.writeQVariant(value)
        ds.writeUInt32(len(wkb))
        ds.writeRawData(wkb)
    ds.writeBool(False)
    qf.close()
    with Reader(f) as r:
        r.read_layers([a])
    assert [x["n"] for x in a.getFeatures()] == [11, 22]
    assert next(a.getFeatures()).geometry().asWkt() == "Point (3 4)"


def write_user_type(ds, name):
    """What Qt writes for a value of a type it has no stream operator for: its type, without content"""
    ds.writeUInt32(127)
    ds.writeInt8(0)
    ds.writeBytes(name + b"\0")


def write_v2(f, layers):
    """A v2 file, with the layers given as (layer, rows): a row is the value of an integer field 'a'
    and a function writing the value of a string field 's'"""
    qf = QFile(f)
    qf.open(QIODevice.OpenModeFlag.WriteOnly)
    ds = QDataStream(qf)
    ds.setVersion(QDataStream.Version.Qt_4_5)
    ds.writeRawData(b"QGis.MemoryLayerData")
    ds.writeUInt32(2)
    wkb = QgsGeometry.fromWkt("POINT(3 4)").asWkb()
    for lyr, rows in layers:
        ds.writeQString(lyr.id())
        ds.writeQString("")
        ds.writeInt16(2)
        for name, qtype, typename in (("a", QMetaType.Type.Int, "integer"), ("s", QMetaType.Type.QString, "string")):
            ds.writeQString(name)
            ds.writeInt16(int(qtype))
            ds.writeQString(typename)
            ds.writeInt16(0)
            ds.writeInt16(0)
            ds.writeQString("")
        for a, write_s in rows:
            ds.writeBool(True)
            ds.writeQVariant(a)
            write_s(ds)
            ds.writeUInt32(len(wkb))
            ds.writeRawData(wkb)
        ds.writeBool(False)
    qf.close()


def text(value):
    return lambda ds: ds.writeQVariant(value)


def unset(ds):
    write_user_type(ds, b"QgsUnsetAttributeValue")


def interval(ds):
    write_user_type(ds, b"QgsInterval")


def list_with_unset(ds):
    ds.writeUInt32(9)
    ds.writeInt8(0)
    ds.writeUInt32(2)
    ds.writeQVariant("in list")
    unset(ds)


@test
def unset_values_written_by_older_versions_are_read_as_null():
    # A .qgs project with a separate .mldata file, as older versions stored it
    Settings.set_mldata_embedded(False)
    path = new_project("t", "qgs")
    a, b = layer("A", 0), layer("B", 0)
    proj.write(path)
    rows_a = [(1, text("x")), (2, unset), (3, text("z")), (4, interval)]
    write_v2(path + ".mldata", [(a, rows_a), (b, [(6, text("w"))])])
    reopen(path)
    assert not plugin.load_failed, dialogs
    got = {f["a"]: f["s"] for f in get("A").getFeatures()}
    assert got[1] == "x" and got[3] == "z", got
    assert not got[2] and not got[4], got
    assert [(f["a"], f["s"]) for f in get("B").getFeatures()] == [(6, "w")]
    assert scan_bytes(Path(path + ".mldata").read_bytes())[1:] == ({"A": 4, "B": 1}, [])
    # Inside lists too
    f = str(WORK / "list.mldata")
    a, b = get("A"), get("B")
    write_v2(f, [(a, [(1, list_with_unset), (2, text("after"))]), (b, [(3, text("w"))])])
    values = []
    with Reader(f) as r:
        r.for_each_layer(lambda _id: values.extend(v for _f, v, _w in r.read_features(r.read_definition()["fields"])))
    assert values == [[1, ["in list", None]], [2, "after"], [3, "w"]], values


@test
def unknown_unreadable_type_is_reported_and_protected():
    Settings.set_mldata_embedded(False)
    path = new_project("t", "qgs")
    a, b = layer("A", 0), layer("B", 0)
    proj.write(path)
    write_v2(
        path + ".mldata", [(a, [(1, text("x")), (2, lambda ds: write_user_type(ds, b"QgsSomethingElse"))]), (b, [])]
    )
    before = Path(path + ".mldata").read_bytes()
    reopen(path)
    assert plugin.load_failed
    assert any("QgsSomethingElse" in t for _k, t in dialogs), dialogs
    assert counts()["A"] == 1
    proj.write(path)
    assert Path(path + ".mldata").read_bytes() == before


@test
def refused_features_are_loaded_with_null_values_and_the_rest_follows():
    Settings.set_mldata_embedded(False)
    path = new_project("t", "qgs")
    a, b = layer("A", 0), layer("B", 0)
    proj.write(path)
    # The memory provider refuses a text in an integer field, and drops the rest of the batch with it
    rows_a = [(1, text("x")), ("not a number", text("y")), (3, text("z"))]
    write_v2(path + ".mldata", [(a, rows_a), (b, [(4, text("w"))])])
    before = Path(path + ".mldata").read_bytes()
    reopen(path)
    assert sorted((f["s"], f["a"] if f["a"] else None) for f in get("A").getFeatures()) == [
        ("x", 1),
        ("y", None),
        ("z", 3),
    ], [f.attributes() for f in get("A").getFeatures()]
    assert counts()["B"] == 1
    # A value is missing: the file must not be replaced without asking
    assert plugin.load_failed
    assert any("needed changes" in t for _k, t in dialogs), dialogs
    proj.write(path)
    assert Path(path + ".mldata").read_bytes() == before


@test
def refused_features_keep_their_ids_in_v3():
    new_project("t")
    a = layer("A", 0, "zzfield:string")
    feats = []
    for i in range(6):
        f = QgsFeature(a.fields())
        f.setAttributes([f"v{i + 1}"])
        feats.append(f)
    a.dataProvider().addFeatures(feats)
    a.dataProvider().deleteFeatures([2, 4])
    f = str(WORK / "refused.mldata")
    with Writer(f, FORMAT_V3, 1) as w:
        w.write_layers([a])
    data = bytearray(Path(f).read_bytes())
    # Declare the text field as an integer one: the provider refuses all its values
    name = "zzfield".encode("utf-16-be")
    at = data.find(name) + len(name)
    assert data[at : at + 4] == int(QMetaType.Type.QString).to_bytes(4, "big")
    data[at : at + 4] = int(QMetaType.Type.Int).to_bytes(4, "big")
    Path(f).write_bytes(bytes(data))
    target = QgsVectorLayer("Point?crs=EPSG:4326", "T", "memory")
    try:
        with Reader(f) as r:
            r.read_layers({a.id(): target})
        raise AssertionError("should have raised")
    except MldataError as e:
        assert "4 features needed changes" in str(e), e
    assert sorted(x.id() for x in target.getFeatures()) == [1, 3, 5, 6]


@test
def unset_values_are_saved_as_null():
    from qgis.core import QgsUnsetAttributeValue

    for file_format in (FORMAT_AUTO, FORMAT_ALWAYS_V3):
        Settings.set_file_format(file_format)
        path = new_project("t")
        a = layer("A", 0)
        f = QgsFeature(a.fields())
        f.setAttributes([5, QgsUnsetAttributeValue("'x'")])
        if not a.dataProvider().addFeatures([f])[0]:
            # QGIS 3.40 refuses them, so they cannot be in a layer there
            assert Qgis.QGIS_VERSION_INT < 34400
            return
        layer("B", 3)
        proj.write(path)
        reopen(path)
        assert not plugin.load_failed, dialogs
        assert counts() == {"A": 1, "B": 3}, counts()
        got = next(get("A").getFeatures())
        assert got["a"] == 5 and not isinstance(got["s"], QgsUnsetAttributeValue) and not got["s"], got.attributes()


@test
def values_qt_cannot_store_are_never_written():
    from qgis.core import QgsInterval, QgsUnsetAttributeValue

    new_project("t")
    a = layer("A", 0)
    field = a.fields()[1]
    for version in (FORMAT_V2, FORMAT_V3):
        w = Writer(str(WORK / "unstreamable.mldata"), version, 1)
        w.open()
        try:
            assert w.streamable(QgsUnsetAttributeValue(), a, field) is None
            assert w.streamable([1, QgsUnsetAttributeValue()], a, field) == [1, None]
            assert w.streamable({"k": QgsUnsetAttributeValue()}, a, field) == {"k": None}
            for value in (QgsInterval(60), [QgsInterval(60)]):
                try:
                    w.streamable(value, a, field)
                    raise AssertionError("should have raised")
                except OSError as e:
                    assert "QgsInterval" in str(e) and "Layer A, field s" in str(e), e
        finally:
            w.close()


@test
def v2_format_bytes_are_unchanged_in_structure():
    """A plain layer must stay in v2 so that older plugin versions can open the project"""
    path = new_project("t")
    layer("A", 5)
    proj.write(path)
    assert scan_bytes(entry_bytes(path))[0] == FORMAT_V2


@test
def backup_is_kept_inside_the_project():
    path = new_project("t")
    layer("A", 3)
    proj.write(path)
    first = entry_bytes(path)
    edit_add_feature(get("A"))
    proj.write(path)
    assert entry_bytes(path, "layers.mldata.bak") == first
    reopen(path)
    assert counts() == {"A": 4}
    edit_add_feature(get("A"))
    proj.write(path)
    assert scan_bytes(entry_bytes(path, "layers.mldata.bak"))[1] == {"A": 4}
    Settings.set_keep_backup(False)
    path = new_project("t2")
    layer("A", 3)
    proj.write(path)
    edit_add_feature(get("A"))
    proj.write(path)
    assert entry_bytes(path, ".bak") is None


@test
def layers_written_with_the_settings_on_removal():
    # An intended removal of one layer among others does not ask
    path = new_project("t")
    a, _b = layer("A", 3), layer("B", 3)
    proj.write(path)
    proj.removeMapLayer(a.id())
    proj.write(path)
    assert scan_bytes(entry_bytes(path))[1] == {"B": 3}
    assert not dialogs, dialogs


@test
def backups_are_off_by_default():
    Settings.get_settings().remove("MemoryLayerSaver/keepBackup")
    assert Settings.keep_backup() is False
    path = new_project("t")
    layer("A", 3)
    proj.write(path)
    edit_add_feature(get("A"))
    proj.write(path)
    assert scan_bytes(entry_bytes(path))[1] == {"A": 4}
    assert entry_bytes(path, ".bak") is None
    # Failed loads are kept whatever the setting
    replace_mldata(path, lambda d: d[: len(d) // 2])
    reopen(path)
    damaged = entry_bytes(path)
    edit_add_feature(get("A"))
    answer["value"] = QMessageBox.StandardButton.Yes
    proj.write(path)
    assert entry_bytes(path, "layers.mldata.failed-load.bak") == damaged


@test
def turning_backups_off_removes_the_existing_one():
    path = new_project("t")
    layer("A", 3)
    proj.write(path)
    edit_add_feature(get("A"))
    proj.write(path)
    assert entry_bytes(path, ".bak") is not None
    reopen(path)
    Settings.set_keep_backup(False)
    proj.write(path)
    assert entry_bytes(path, ".bak") is None
    assert scan_bytes(entry_bytes(path))[1] == {"A": 4}
    reopen(path)
    assert counts() == {"A": 4}


@test
def original_plugin_active_means_this_one_stands_aside():
    from qgis import utils as qgis_utils

    path = new_project("t")
    layer("A", 3)
    proj.write(path)
    good = entry_bytes(path)
    plugin_id = "MemoryLayerSaver"

    shown = []
    original_create = iface.bar.createMessage

    def spy(title, text):
        shown.append(text)
        return original_create(title, text)

    iface.bar.createMessage = spy
    qgis_utils.active_plugins.append(plugin_id)
    unload = qgis_utils.unloadPlugin
    unloaded = []

    def fake_unload(name):
        unloaded.append(name)
        qgis_utils.active_plugins.remove(name)
        return True

    qgis_utils.unloadPlugin = fake_unload
    try:
        # Neither loading nor saving, and a single warning
        reopen(path)
        assert get("A").featureCount() == 0
        edit_add_feature(get("A"))
        proj.write(path)
        assert entry_bytes(path) == good
        proj.write(path)
        assert len([t for t in shown if "original" in t]) == 1, shown

        # Disabling it through the button takes over, without losing the pending change
        plugin.disable_original_plugin()
        assert unloaded == [plugin_id]
        assert QgsSettings().value(f"PythonPlugins/{plugin_id}", None, bool) is False
    finally:
        qgis_utils.unloadPlugin = unload
        if plugin_id in qgis_utils.active_plugins:
            qgis_utils.active_plugins.remove(plugin_id)
        del iface.bar.createMessage
    assert get("A").featureCount() == 1, "the layer already holds a feature: left as it is"
    assert plugin.has_modified_layers
    proj.write(path)
    assert scan_bytes(entry_bytes(path))[1] == {"A": 1}
    assert not plugin.load_failed


@test
def plugin_id_is_not_the_one_of_the_original():
    assert Path(__file__).exists()
    package = sys.modules[MemoryLayerSaver.__module__].__package__
    assert package == "MemoryLayerSaverDanzig", package
    assert not [m for m in sys.modules if m == "MemoryLayerSaver" or m.startswith("MemoryLayerSaver.")]


@test
def emptying_all_layers_asks_first():
    path = new_project("t")
    a = layer("A", 3)
    proj.write(path)
    good = entry_bytes(path)
    a.startEditing()
    a.deleteFeatures([f.id() for f in a.getFeatures()])
    a.commitChanges()
    proj.write(path)
    assert entry_bytes(path) == good
    assert any(k == "warning" for k, _ in dialogs), dialogs
    answer["value"] = QMessageBox.StandardButton.Yes
    proj.write(path)
    assert scan_bytes(entry_bytes(path))[1] == {"A": 0}


@test
def qgs_project_and_legacy_storage():
    path = new_project("t", "qgs")
    layer("A", 3)
    proj.write(path)
    assert Path(path[:-4] + "_attachments.zip").exists()
    reopen(path)
    assert counts() == {"A": 3}
    Settings.set_mldata_embedded(False)
    path = new_project("t2")
    layer("A", 3)
    proj.write(path)
    assert Path(path + ".mldata").exists()
    edit_add_feature(get("A"))
    proj.write(path)
    assert Path(path + ".mldata.bak").exists()
    reopen(path)
    assert counts() == {"A": 4}


@test
def warning_setting_is_restored_and_saved_layers_opt_out():
    settings = Settings.get_settings()
    settings.setValue("MemoryLayerSaver/memoryLayerSaveSetting", True)
    QgsSettings().setValue("askToSaveMemoryLayers", False, section=QgsSettings.Section.App)
    Settings.restore_ask_to_save_memory_layers()
    assert QgsSettings().value("askToSaveMemoryLayers", None, bool, section=QgsSettings.Section.App) is True
    assert not settings.contains("MemoryLayerSaver/memoryLayerSaveSetting")

    new_project("t")
    saved = layer("Saved", 1)
    excluded = QgsVectorLayer("Point?crs=EPSG:4326&field=a:integer", "Excluded", "memory")
    excluded.setCustomProperty("SaveMemoryProvider", False)
    proj.addMapLayer(excluded)
    assert saved.customProperty("skipMemoryLayersCheck") == 1
    assert excluded.customProperty("skipMemoryLayersCheck") is None
    proj.removeMapLayer(saved.id())


@test
def excluded_and_temporary_file_layers_are_warned_about_and_convertible():
    path = new_project("t")
    excluded = layer("Excluded", 0, add=False)
    excluded.dataProvider().addFeatures([QgsFeature(excluded.fields())])
    excluded.setCustomProperty("SaveMemoryProvider", False)
    proj.addMapLayer(excluded)

    source = layer("Src", 4, add=False)
    temp_gpkg = f"{QDir.tempPath()}/mls_test_{os.getpid()}.gpkg"
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    assert QgsVectorFileWriter.writeAsVectorFormatV3(source, temp_gpkg, proj.transformContext(), options)[0] == 0
    temp = QgsVectorLayer(temp_gpkg, "TempOutput", "ogr")
    assert temp.isValid(), temp_gpkg
    assert temp.isTemporary(), temp.source()
    proj.addMapLayer(temp)
    iface.bar.messages.clear()
    shown = []
    original = iface.bar.createMessage

    def spy(title, text):
        shown.append(text)
        return original(title, text)

    iface.bar.createMessage = spy
    try:
        proj.write(path)
        assert any("Excluded" in t and "TempOutput" in t for t in shown), shown
        shown.clear()
        proj.write(path)
        assert not shown, "warned twice"
    finally:
        del iface.bar.createMessage

    plugin.convert_temporary_layers()
    converted = get("TempOutput")
    assert converted.dataProvider().name() == "memory" and converted.featureCount() == 4
    assert proj.layerTreeRoot().findLayer(converted.id()) is not None
    assert Settings.is_saved_layer(converted)
    proj.write(path)
    reopen(path)
    assert get("TempOutput").featureCount() == 4
    proj.clear()
    QCoreApplication.processEvents()
    try:
        os.remove(temp_gpkg)
    except OSError:
        pass


@test
def export_to_geopackage_includes_filtered_features_and_can_switch():
    new_project("t")
    a, same_name = layer("A b", 10), layer("A b", 2)
    with_fid = layer("F", 2, "fid:integer&field=x:string")
    a.setSubsetString('"a" < 3')
    editing = layer("E", 1)
    editing.startEditing()
    gpkg = str(Path(tempfile.mkdtemp(dir=WORK)) / "out.gpkg")
    exported, errors = layer_tools.export_to_geopackage([a, same_name, with_fid, editing], gpkg)
    assert list(errors) == ["E"], errors
    assert {table for _path, table in exported.values()} == {"A_b", "A_b_2", "F"}, exported
    assert a.subsetString() == '"a" < 3' and a.featureCount() == 3
    check = QgsVectorLayer(f"{gpkg}|layername=A_b", "c", "ogr")
    assert check.isValid() and check.featureCount() == 10
    del check
    editing.rollBack()
    style_before = a.renderer().type()
    layer_tools.switch_to_geopackage(exported)
    assert a.dataProvider().name() == "ogr" and a.featureCount() == 3 and a.subsetString() == '"a" < 3'
    assert same_name.isValid() and same_name.featureCount() == 2
    assert with_fid.isValid() and with_fid.featureCount() == 2
    assert a.renderer().type() == style_before
    assert not Settings.is_saved_layer(a)
    assert a.customProperty("skipMemoryLayersCheck") is None


def table_rows(path, table, field):
    check = QgsVectorLayer(f"{path}|layername={table}", "check", "ogr")
    assert check.isValid(), (path, table)
    return sorted(str(f[field]) for f in check.getFeatures())


@test
def export_keeps_any_field_named_fid():
    cases = {
        "dup_int": ("fid:integer", [1, 1, 2], ["1", "1", "2"]),
        "unique_int": ("fid:integer", [5, 9], ["5", "9"]),
        "upper": ("FID:integer", [1, 1], ["1", "1"]),
        "text": ("fid:string", ["abc", "abc"], ["abc", "abc"]),
        "decimal": ("fid:double", [1.5, 1.5], ["1.5", "1.5"]),
    }
    new_project("t")
    gpkg = str(Path(tempfile.mkdtemp(dir=WORK)) / "fid.gpkg")
    layers = []
    for name, (definition, values, _expected) in cases.items():
        lyr = layer(name, 0, definition)
        feats = []
        for value in values:
            f = QgsFeature(lyr.fields())
            f.setAttributes([value])
            f.setGeometry(QgsGeometry.fromWkt("POINT(1 1)"))
            feats.append(f)
        assert lyr.dataProvider().addFeatures(feats)[0]
        layers.append(lyr)
    exported, errors = layer_tools.export_to_geopackage(layers, gpkg)
    assert not errors, errors
    for name, (definition, _values, expected) in cases.items():
        assert table_rows(gpkg, name, definition.split(":")[0]) == expected, name


@test
def export_keeps_empty_fid_values():
    new_project("t")
    lyr = layer("N", 0, "fid:integer&field=x:string")
    feats = [QgsFeature(lyr.fields()) for _i in range(2)]
    lyr.dataProvider().addFeatures(feats)
    gpkg = str(Path(tempfile.mkdtemp(dir=WORK)) / "n.gpkg")
    assert not layer_tools.export_to_geopackage([lyr], gpkg)[1]
    check = QgsVectorLayer(f"{gpkg}|layername=N", "check", "ogr")
    values = [f["fid"] for f in check.getFeatures()]
    assert len(values) == 2 and not any(value not in (None, NULL) for value in values), values


@test
def export_handles_other_awkward_field_names():
    new_project("t")
    fields = (
        "fid:integer&field=gpkg_fid:integer&field=geom:string&field=geometry:string&field=abc:string&field=ABC:string"
    )
    lyr = layer("W", 2, fields)
    lyr.dataProvider().changeAttributeValues(
        {f.id(): {1: 7, 2: "g", 3: "h", 4: "low", 5: "up"} for f in lyr.getFeatures()}
    )
    gpkg = str(Path(tempfile.mkdtemp(dir=WORK)) / "w.gpkg")
    exported, errors = layer_tools.export_to_geopackage([lyr], gpkg)
    assert not errors, errors
    check = QgsVectorLayer(f"{gpkg}|layername=W", "check", "ogr")
    assert check.featureCount() == 2
    names = {x.name().lower() for x in check.fields()}
    assert {"fid", "gpkg_fid", "geom", "geometry", "abc", "abc_2"} <= names, names
    first = next(check.getFeatures())
    assert first["gpkg_fid"] == 7 and first["geom"] == "g" and first["abc"] == "low" and first["ABC_2"] == "up"
    assert first.hasGeometry() and first.geometry().asWkt() == "Point (0 0)"


@test
def switched_layer_with_fid_field_keeps_filter_and_values():
    new_project("t")
    lyr = layer("S", 0, "fid:integer&field=x:string")
    feats = []
    for value in (1, 1, 2):
        f = QgsFeature(lyr.fields())
        f.setAttributes([value, "v"])
        f.setGeometry(QgsGeometry.fromWkt("POINT(1 1)"))
        feats.append(f)
    lyr.dataProvider().addFeatures(feats)
    lyr.setSubsetString('"fid" = 1')
    gpkg = str(Path(tempfile.mkdtemp(dir=WORK)) / "s.gpkg")
    exported, errors = layer_tools.export_to_geopackage([lyr], gpkg)
    assert not errors, errors
    layer_tools.switch_to_geopackage(exported)
    assert lyr.dataProvider().name() == "ogr" and lyr.featureCount() == 2, lyr.featureCount()
    assert sorted(f["fid"] for f in lyr.getFeatures()) == [1, 1]


@test
def failed_export_leaves_nothing_and_never_switches():
    new_project("t")
    good, bad, last = layer("Good", 3), layer("Bad", 3), layer("Last", 3)
    gpkg = str(Path(tempfile.mkdtemp(dir=WORK)) / "f.gpkg")
    real = QgsVectorFileWriter.writeAsVectorFormatV3

    class Failing:
        @staticmethod
        def writeAsVectorFormatV3(lyr, path, context, options):
            result = real(lyr, path, context, options)
            if lyr.name() == "Bad":
                return (QgsVectorFileWriter.WriterError.ErrFeatureWriteFailed, "Feature write errors:\nboom", "", "")
            return result

    original = layer_tools.QgsVectorFileWriter
    Writer_ = type(
        "W", (), {k: getattr(original, k) for k in ("SaveVectorOptions", "ActionOnExistingFile", "WriterError")}
    )
    Writer_.writeAsVectorFormatV3 = Failing.writeAsVectorFormatV3
    layer_tools.QgsVectorFileWriter = Writer_
    try:
        exported, errors = layer_tools.export_to_geopackage([good, bad, last], gpkg)
    finally:
        layer_tools.QgsVectorFileWriter = original
    assert list(errors) == ["Bad"], errors
    assert [lyr.name() for lyr in exported] == ["Good", "Last"]
    assert not QgsVectorLayer(f"{gpkg}|layername=Bad", "check", "ogr").isValid(), "incomplete table left"
    assert QgsVectorLayer(f"{gpkg}|layername=Good", "check", "ogr").featureCount() == 3
    assert QgsVectorLayer(f"{gpkg}|layername=Last", "check", "ogr").featureCount() == 3
    assert bad.dataProvider().name() == "memory"


@test
def separate_files_have_safe_unique_names_and_keep_existing_files():
    new_project("t")
    folder = Path(tempfile.mkdtemp(dir=WORK))
    (folder / "A_b.gpkg").write_bytes(b"existing")
    names = ["A b", "A b", 'x/y\\z:*?"<>|', "CON", "Övezethatár", "...", "gpkg_table"]
    layers = [layer(name, 2) for name in names]
    exported, errors = layer_tools.export_to_separate_geopackages(layers, str(folder))
    assert not errors, errors
    assert (folder / "A_b.gpkg").read_bytes() == b"existing"
    files = {Path(path).name for path, _table in exported.values()}
    assert files == {
        "A_b_2.gpkg",
        "A_b_3.gpkg",
        "x_y_z.gpkg",
        "CON_layer.gpkg",
        "Övezethatár.gpkg",
        "layer.gpkg",
        "gpkg_table.gpkg",
    }, files
    for lyr, (path, table) in exported.items():
        assert QgsVectorLayer(f"{path}|layername={table}", "check", "ogr").featureCount() == 2, (path, table)
    layer_tools.switch_to_geopackage(exported)
    assert all(lyr.dataProvider().name() == "ogr" and lyr.featureCount() == 2 for lyr in layers)


@test
def failed_separate_export_removes_its_file():
    new_project("t")
    folder = Path(tempfile.mkdtemp(dir=WORK))
    bad = layer("Bad", 3)
    real_export = layer_tools.export_layer

    def fail(lyr, path, table, overwrite):
        real_export(lyr, path, table, overwrite)
        return "boom"

    layer_tools.export_layer = fail
    try:
        exported, errors = layer_tools.export_to_separate_geopackages([bad], str(folder))
    finally:
        layer_tools.export_layer = real_export
    assert not exported and list(errors) == ["Bad"]
    assert not list(folder.glob("*.gpkg")), list(folder.glob("*"))


@test
def export_dialog_fits_the_screen_with_many_errors():
    line = "Feature creation error (OGR error: failed to execute insert : UNIQUE constraint failed: Övezethatár.fid)"
    many = "Feature write errors:\n" + "\n".join([line] * 5000)
    errors = {f"Layer {i}": many for i in range(40)}
    assert layer_tools.short_error(many) == f"{line[:100]}... (5000 times)", layer_tools.short_error(many)
    summary = layer_tools.export_errors_summary(errors)
    assert len(summary.splitlines()) == 6 and "35 more" in summary, summary
    box = plugin.export_result_box("1 layers exported.\n\nNot exported:\n" + summary, errors, True)
    assert box.detailedText().count(line) == 5000 * 40
    # Pixels depend on the fonts of the platform: it is the content of the main text which has to stay small
    assert len(box.text().splitlines()) <= 10 and len(box.text()) < 1000, box.text()


@test
def layer_information_fits_the_screen_and_sorts_every_column():
    new_project("t")
    for i in range(300):
        layer(f"Layer with a rather long name, as they often are in real projects {i % 7}", i % 5)
    big = layer("Big", 2000)
    dialog = plugin.info_dialog()
    table = dialog.table
    assert table.rowCount() == 301
    available = dialog.screen().availableGeometry()
    assert dialog.height() <= available.height() * 0.8 and dialog.width() <= available.width() * 0.8
    assert "301 memory layers, 2600 features" in dialog.findChild(QLabel).text()

    def column(index):
        return [table.item(row, index).text() for row in range(table.rowCount())]

    # Numbers sort as numbers, not as text
    table.sortItems(1, Qt.SortOrder.DescendingOrder)
    assert column(1)[:2] == ["2000", "4"], column(1)[:2]
    # The size is the one the layer takes in the saved data
    size = Writer.layer_size(big, FORMAT_V2)
    with Writer(str(WORK / "size.mldata"), FORMAT_V2) as w:
        w.write_layer(big)
    assert size == Path(WORK / "size.mldata").stat().st_size - 24, size
    table.sortItems(2, Qt.SortOrder.DescendingOrder)
    assert table.item(0, 0).text() == "Big" and "KB" in table.item(0, 2).text(), column(2)[:2]
    for index in range(table.columnCount()):
        table.sortItems(index, Qt.SortOrder.AscendingOrder)
    table.sortItems(0, Qt.SortOrder.AscendingOrder)
    assert column(0)[0] == "Big", column(0)[:2]
    dialog.deleteLater()
    proj.clear()
    assert plugin.info_dialog() is None


def run_export(mode, target, answer_yes=False):
    """Go through the whole export of the plugin, with what the user would choose"""
    import MemoryLayerSaverDanzig.memory_layer_saver as module

    calls = []
    real_ask = plugin.ask_for_separate_files
    real_box = plugin.export_result_box
    real_save = QFileDialog.getSaveFileName
    real_folder = QFileDialog.getExistingDirectory

    def box(message, errors, ask):
        dialogs.append(("result", message))
        result = real_box(message, errors, ask)
        result.exec = lambda: QMessageBox.StandardButton.Yes if answer_yes else QMessageBox.StandardButton.No
        return result

    plugin.ask_for_separate_files = lambda count: calls.append(count) or mode
    plugin.export_result_box = box
    QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (target, ""))
    QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: target)
    try:
        plugin.export_layers()
    finally:
        del plugin.ask_for_separate_files
        del plugin.export_result_box
        QFileDialog.getSaveFileName = real_save
        QFileDialog.getExistingDirectory = real_folder
    assert module.export_errors_summary
    return calls


@test
def export_menu_asks_how_only_with_several_layers():
    new_project("t")
    one = layer("One", 2)
    folder = Path(tempfile.mkdtemp(dir=WORK))
    assert run_export(False, str(folder / "single")) == []
    assert (folder / "single.gpkg").exists()
    assert one.dataProvider().name() == "memory"
    two = layer("Two", 3)
    assert run_export(True, str(folder), True) == [2]
    assert (folder / "One.gpkg").exists() and (folder / "Two.gpkg").exists()
    assert one.dataProvider().name() == "ogr" and two.featureCount() == 3


@test
def export_menu_can_be_cancelled():
    new_project("t")
    a, _b = layer("A", 2), layer("B", 2)
    folder = Path(tempfile.mkdtemp(dir=WORK))
    run_export(None, str(folder))
    assert not list(folder.iterdir())
    assert a.dataProvider().name() == "memory"


@test
def recovery_scan_and_restore_from_bak_and_damaged_files():
    for file_format, expect_crs in ((FORMAT_AUTO, "EPSG:3857"), (FORMAT_ALWAYS_V3, "EPSG:4326")):
        Settings.set_file_format(file_format)
        path = new_project("t")
        proj.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
        layer("A", 6), layer("B", 4, "x:integer")
        proj.write(path)
        archive_entries = layer_tools.mldata_entries(path)
        assert len(archive_entries) == 1, archive_entries
        folder = tempfile.mkdtemp(dir=WORK)
        f = layer_tools.extract_entry(path, archive_entries[0], folder)
        proj.clear()
        proj.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
        with Reader(f) as r:
            infos = r.scan()
        assert {i["name"]: i["features"] for i in infos} == {"A": 6, "B": 4}, infos
        assert not any(i["error"] for i in infos)
        added = layer_tools.restore_layers(f, infos)
        assert sorted(x.name() for x in added) == ["A", "B"]
        restored = get("A")
        assert restored.featureCount() == 6
        assert restored.wkbType() == QgsWkbTypes.Type.Point if hasattr(QgsWkbTypes, "Type") else True
        assert next(restored.getFeatures()).geometry().asWkt() == "Point (0 0)"
        assert restored.crs().authid() == expect_crs, restored.crs().authid()
        assert Settings.is_saved_layer(restored)

    # Damaged: what precedes the damage is reported and restored
    new_project("t")
    a = layer("A", 50)
    f = str(WORK / "dmg.mldata")
    with Writer(f) as w:
        w.write_layers([a])
    data = Path(f).read_bytes()
    Path(f).write_bytes(data[: len(data) // 2])
    with Reader(f) as r:
        infos = r.scan()
    assert infos[0]["error"] and 0 < infos[0]["features"] < 50, infos
    proj.clear()
    try:
        layer_tools.restore_layers(f, infos)
    except MldataError:
        pass
    assert get("A").featureCount() == infos[0]["features"]


@test
def newer_legacy_file_is_flagged():
    path = new_project("t")
    layer("A", 3)
    proj.write(path)
    legacy = path + ".mldata"
    Path(legacy).write_bytes(entry_bytes(path))
    later = Path(path).stat().st_mtime + 60
    os.utime(legacy, (later, later))
    iface.bar.messages.clear()
    reopen(path)
    assert any("more recent" in m for m in iface.bar.messages), iface.bar.messages


@test
def large_layer_batches_and_progress():
    path = new_project("t")
    a = layer("A", 60000)
    proj.write(path)
    assert not slot_errors, slot_errors
    reopen(path)
    assert counts() == {"A": 60000}
    assert [f["a"] for f in get("A").getFeatures()][-1] == 59999


def temp_gpkg_layer(n=10):
    src = layer("T", n, add=False)
    path = str(Path(tempfile.mkdtemp()) / "t.gpkg")
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    QgsVectorFileWriter.writeAsVectorFormatV3(src, path, proj.transformContext(), options)
    lyr = QgsVectorLayer(path, "T", "ogr")
    proj.addMapLayer(lyr)
    return lyr


def change_value(lyr, fid, value):
    lyr.startEditing()
    assert lyr.changeAttributeValue(fid, 0, value)
    assert lyr.commitChanges(), lyr.commitErrors()


@test
def embedded_data_is_loaded_with_the_separate_file_setting():
    path = new_project("t")
    layer("A", 5)
    proj.write(path)
    proj.clear()
    Settings.set_mldata_embedded(False)
    reopen(path)
    assert counts() == {"A": 5}
    # the next save moves the data, with nothing outdated left behind
    assert proj.write(path)
    assert entry_bytes(path) is None and Path(path + ".mldata").stat().st_size > 0
    reopen(path)
    assert counts() == {"A": 5}


@test
def switching_to_a_separate_file_leaves_no_outdated_embedded_data():
    path = new_project("t")
    layer("A", 5)
    proj.write(path)
    Settings.set_mldata_embedded(False)
    edit_add_feature(get("A"))
    proj.write(path)
    proj.clear()
    # opened by someone with the default settings
    Settings.set_mldata_embedded(True)
    reopen(path)
    assert counts() == {"A": 6}


@test
def different_embedded_data_is_pointed_out_and_kept():
    path = new_project("t")
    a = layer("A", 5)
    proj.write(path)
    embedded = entry_bytes(path)
    # as older versions left it: a separate file next to embedded data
    edit_add_feature(a)
    with Writer(path + ".mldata") as w:
        w.write_layers([a])
    Settings.set_mldata_embedded(False)
    reopen(path)
    assert counts() == {"A": 6}
    assert any("embeds different data" in m for m in iface.bar.messages), iface.bar.messages
    assert proj.write(path)
    assert entry_bytes(path) is None
    assert Path(path + ".mldata.embedded.bak").read_bytes() == embedded


@test
def damaged_embedded_data_is_kept_when_moving_to_a_separate_file():
    path = new_project("t")
    layer("A", 50), layer("B", 50)
    proj.write(path)
    replace_mldata(path, lambda d: d[: len(d) // 2])
    half = entry_bytes(path)
    Settings.set_mldata_embedded(False)
    reopen(path)
    assert plugin.load_failed
    assert proj.write(path)
    assert Path(path + ".mldata.embedded.bak").read_bytes() == half


@test
def save_as_over_another_project_with_separate_files():
    Settings.set_mldata_embedded(False)
    other = new_project("other")
    layer("Old", 2)
    proj.write(other)
    path = new_project("t")
    layer("A", 7)
    proj.write(path)
    assert not plugin.has_modified_layers
    proj.write(other)
    reopen(other)
    assert counts() == {"A": 7}
    reopen(path)
    assert counts() == {"A": 7}


@test
def excluding_and_including_a_loaded_layer_takes_effect_at_once():
    path = new_project("t")
    a = layer("A", 2, add=False)
    a.setCustomProperty("SaveMemoryProvider", False)
    proj.addMapLayer(a)
    assert a.customProperty("skipMemoryLayersCheck") is None
    a.setCustomProperty("SaveMemoryProvider", True)
    assert a.customProperty("skipMemoryLayersCheck") == 1
    proj.write(path)
    change_value(a, 1, 42)
    assert plugin.has_modified_layers
    proj.write(path)
    reopen(path)
    assert sorted(f["a"] for f in get("A").getFeatures()) == [1, 42]
    get("A").setCustomProperty("SaveMemoryProvider", False)
    # QGIS has to warn about it on exit again
    assert get("A").customProperty("skipMemoryLayersCheck") is None
    get("A").removeCustomProperty("SaveMemoryProvider")
    assert get("A").customProperty("skipMemoryLayersCheck") == 1


@test
def loaded_layer_with_a_filter_hiding_everything_is_not_loaded_twice():
    a = layer("A", 3)
    a.setSubsetString('"a" > 100')
    assert a.featureCount() == 0
    f = str(WORK / "hidden.mldata")
    with Writer(f) as w:
        w.write_layers([a])
    with Reader(f) as r:
        r.read_layers([a])
    a.setSubsetString("")
    assert a.featureCount() == 3


@test
def field_the_provider_does_not_support_does_not_shift_the_others():
    a, b = layer("A", 3), layer("B", 2)
    a.startEditing()
    for fid in (1, 2, 3):
        a.changeAttributeValue(fid, 1, f"s{fid}")
    assert a.commitChanges()

    class Provider:
        def __getattr__(self, name):
            return getattr(a.dataProvider(), name)

        def fields(self):
            fields = QgsFields()
            fields.append(QgsField("a", QMetaType.Type.QColor, "color"))
            fields.append(a.dataProvider().fields()[1])
            return fields

    class Layer:
        def __getattr__(self, name):
            return getattr(a, name)

        def dataProvider(self):
            return Provider()

    for version in (FORMAT_V2, FORMAT_V3):
        f = str(WORK / f"unsupported{version}.mldata")
        with Writer(f, version, 2) as w:
            w.write_layers([Layer(), b])
        new_a, new_b = QgsVectorLayer("Point", "A", "memory"), QgsVectorLayer("Point", "B", "memory")
        try:
            with Reader(f) as r:
                r.read_layers({a.id(): new_a, b.id(): new_b})
            raise AssertionError("the missing field was not reported")
        except MldataError as e:
            assert "field a of type color" in str(e), e
        assert [x.name() for x in new_a.fields()] == ["s"]
        assert [x["s"] for x in new_a.getFeatures()] == ["s1", "s2", "s3"]
        assert new_b.featureCount() == 2


@test
def converting_a_filtered_layer_keeps_everything():
    lyr = temp_gpkg_layer()
    lyr.setSubsetString('"a" < 3')
    proj.layerTreeRoot().findLayer(lyr.id()).setItemVisibilityChecked(False)
    converted = layer_tools.convert_to_memory_layer(lyr)
    assert converted.featureCount() == 3 and converted.subsetString() == '"a" < 3'
    assert not proj.layerTreeRoot().findLayer(converted.id()).itemVisibilityChecked()
    converted.setSubsetString("")
    assert converted.featureCount() == 10


@test
def restoring_from_a_file_which_is_no_archive_is_reported():
    bad = WORK / "bad.qgz"
    bad.write_bytes(b"not a zip")
    original = QFileDialog.getOpenFileName
    QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(bad), ""))
    try:
        plugin.restore_from_file()
    finally:
        QFileDialog.getOpenFileName = original
    assert len(dialogs) == 1 and dialogs[0][0] == "warning", dialogs


@test
def geometry_field_does_not_stop_a_forced_v2_save():
    Settings.set_file_format(FORMAT_ALWAYS_V2)
    path = new_project("t")
    g = QgsVectorLayer("Point?crs=EPSG:4326", "G", "memory")
    g.dataProvider().addAttributes([QgsField("g", QMetaType.Type.User, "geometry")])
    g.updateFields()
    f = QgsFeature(g.fields())
    f.setAttributes(
        [QgsReferencedGeometry(QgsGeometry.fromWkt("POINT(1 2)"), QgsCoordinateReferenceSystem("EPSG:4326"))]
    )
    g.dataProvider().addFeatures([f])
    proj.addMapLayer(g)
    layer("B", 3)
    proj.write(path)
    assert not iface.bar.messages, iface.bar.messages
    reopen(path)
    assert not plugin.load_failed
    assert counts() == {"G": 1, "B": 3}


def open_without_plugin(path):
    """The plugin has to be created again after this"""
    proj.clear()
    plugin.unload()
    assert proj.read(path)
    assert set(counts().values()) == {0}


def enable_plugin():
    global plugin
    plugin = MemoryLayerSaver()
    plugin.initGui()


@test
def enabling_the_plugin_loads_the_open_project():
    path = new_project("t")
    layer("A", 5), layer("B", 5)
    proj.write(path)
    open_without_plugin(path)
    edit_add_feature(get("A"))
    enable_plugin()
    # A already holds something, B would have been replaced with nothing on the next save
    assert counts() == {"A": 1, "B": 5}
    proj.write(path)
    reopen(path)
    assert counts() == {"A": 1, "B": 5}


@test
def enabling_the_plugin_during_an_edit_session_protects_the_file():
    path = new_project("t")
    layer("A", 5), layer("B", 5)
    proj.write(path)
    good = entry_bytes(path)
    open_without_plugin(path)
    get("B").startEditing()
    enable_plugin()
    assert plugin.load_failed
    edit_add_feature(get("A"))
    proj.write(path)
    assert entry_bytes(path) == good
    get("B").rollBack()


@test
def reloading_the_plugin_leaves_loaded_layers_alone():
    path = new_project("t")
    layer("A", 5)
    layer("Empty", 0)
    proj.write(path)
    plugin.unload()
    enable_plugin()
    assert counts() == {"A": 5, "Empty": 0}
    assert not iface.bar.messages and not dialogs


@test
def data_which_cannot_be_kept_aside_is_not_overwritten():
    path = new_project("t")
    layer("A", 50), layer("B", 50)
    proj.write(path)
    replace_mldata(path, lambda d: d[: len(d) // 2])
    half = entry_bytes(path)
    reopen(path)
    answer["value"] = QMessageBox.StandardButton.Yes

    class NoCopy(QFile):
        copy = staticmethod(lambda *args: False)

    edit_add_feature(next(lyr for lyr in proj.mapLayers().values() if lyr.featureCount()))
    memory_layer_saver.QFile = NoCopy
    try:
        # The project itself has to be saved nonetheless
        assert proj.write(path), proj.error()
    finally:
        memory_layer_saver.QFile = QFile
    assert entry_bytes(path) == half
    assert plugin.load_failed and plugin.has_modified_layers


@test
def export_reports_every_layer_of_the_same_name():
    a, b = layer("S", 1), layer("S", 1)
    a.startEditing(), b.startEditing()
    for export, target in (
        (layer_tools.export_to_geopackage, str(WORK / "same.gpkg")),
        (layer_tools.export_to_separate_geopackages, str(WORK)),
    ):
        exported, errors = export([a, b], target)
        assert not exported and len(errors) == 2, errors
    a.rollBack(), b.rollBack()


def export_menu_to(target):
    """Run the export of a project with a single layer. Returns the texts of the result boxes."""
    shown = []

    class Box:
        def exec(self):
            return QMessageBox.StandardButton.No

    def result_box(message, errors, ask):
        shown.append(message)
        return Box()

    original = QFileDialog.getSaveFileName
    QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (target, ""))
    plugin.export_result_box = result_box
    try:
        plugin.export_layers()
    finally:
        QFileDialog.getSaveFileName = original
        del plugin.export_result_box
    return shown


@test
def export_never_replaces_a_file_the_project_uses():
    target = str(Path(tempfile.mkdtemp(dir=WORK)) / "used.gpkg")
    exported, errors = layer_tools.export_to_geopackage([layer("First", 4)], target)
    assert not errors
    layer_tools.switch_to_geopackage(exported)
    layer("Second", 2)
    assert export_menu_to(target) == []
    assert dialogs and "used by layers of this project" in dialogs[-1][1], dialogs
    assert get("First").featureCount() == 4


@test
def export_asks_before_replacing_a_file_named_without_extension():
    target = Path(tempfile.mkdtemp(dir=WORK)) / "out.gpkg"
    target.write_bytes(b"something else")
    layer("A", 2)
    assert export_menu_to(str(target.with_suffix(""))) == []
    assert target.read_bytes() == b"something else"
    answer["value"] = QMessageBox.StandardButton.Yes
    assert len(export_menu_to(str(target.with_suffix("")))) == 1
    assert target.read_bytes() != b"something else"


@test
def geometries_of_another_type_than_the_layer_are_loaded():
    """An edit can store a line or a collection in a polygon layer, but the provider refuses it in a new feature"""
    polygon = "POLYGON((0 0,1 0,1 1,0 0))"
    for file_format in (FORMAT_ALWAYS_V2, FORMAT_ALWAYS_V3):
        Settings.set_file_format(file_format)
        path = new_project("t")
        lyr = QgsVectorLayer("Polygon?crs=EPSG:23700&field=a:integer", "Mixed", "memory")
        for i in range(5):
            f = QgsFeature(lyr.fields())
            f.setAttribute(0, i)
            f.setGeometry(QgsGeometry.fromWkt(polygon))
            lyr.dataProvider().addFeatures([f])
        proj.addMapLayer(lyr)
        layer("Next", 3)
        lyr.startEditing()
        lyr.changeGeometry(2, QgsGeometry.fromWkt(f"GEOMETRYCOLLECTION({polygon},LINESTRING(0 0,5 5))"))
        lyr.changeGeometry(4, QgsGeometry.fromWkt("LINESTRING(0 0,5 5)"))
        assert lyr.commitChanges(), lyr.commitErrors()
        expected = [(f[0], f.geometry().asWkt()) for f in lyr.getFeatures()]
        proj.write(path)
        reopen(path)
        assert not plugin.load_failed and not dialogs, dialogs
        assert [(f[0], f.geometry().asWkt()) for f in get("Mixed").getFeatures()] == expected
        assert get("Next").featureCount() == 3


@test
def damaged_separate_file_stays_protected_after_saving_a_copy():
    """Plugins which save backup copies write the project under another name, then set its name back"""
    Settings.set_mldata_embedded(False)
    Settings.set_keep_backup(False)
    path = new_project("t")
    layer("A", 50), layer("B", 50), layer("C", 50)
    proj.write(path)
    mldata = Path(path + ".mldata")
    half = mldata.read_bytes()[: mldata.stat().st_size // 2]
    mldata.write_bytes(half)
    reopen(path)
    assert plugin.load_failed
    dialogs.clear()

    # The copy replaces nothing: there is no question, not even the second time
    for _i in range(2):
        proj.write(str(Path(path).with_name("t.bak.qgz")))
        proj.setFileName(path)
        edit_add_feature(next(lyr for lyr in proj.mapLayers().values() if lyr.featureCount()))
    assert not dialogs, dialogs
    proj.write(path)
    assert dialogs and mldata.read_bytes() == half

    answer["value"] = QMessageBox.StandardButton.Yes
    proj.write(path)
    assert mldata.read_bytes() != half and not plugin.load_failed
    assert Path(path + ".mldata.failed-load.bak").read_bytes() == half


@test
def table_without_geometry_is_restored_from_a_v2_file():
    path = new_project("t")
    table = QgsVectorLayer("NoGeometry?field=a:integer", "Table", "memory")
    f = QgsFeature(table.fields())
    f.setAttribute(0, 7)
    table.dataProvider().addFeatures([f])
    proj.addMapLayer(table)
    proj.write(path)
    data = Path(path).with_name("x.mldata")
    data.write_bytes(entry_bytes(path))
    proj.clear()
    with Reader(str(data)) as r:
        infos = r.scan()
    assert r.version == FORMAT_V2
    (restored,) = layer_tools.restore_layers(str(data), infos)
    assert restored.isValid() and [f[0] for f in restored.getFeatures()] == [7]


def reset():
    proj.clear()
    dialogs.clear()
    slot_errors.clear()
    iface.bar.messages.clear()
    answer["value"] = QMessageBox.StandardButton.No
    Settings.set_mldata_embedded(True)
    Settings.set_file_format(FORMAT_AUTO)
    Settings.set_always_rewrite(False)
    Settings.set_keep_backup(True)


print("QGIS", Qgis.QGIS_VERSION)
failed = 0
only = sys.argv[3:] or None
for fn in tests:
    if only and fn.__name__ not in only:
        continue
    reset()
    try:
        fn()
        print("PASS", fn.__name__)
    except Exception:
        failed += 1
        print("FAIL", fn.__name__)
        print("   ", traceback.format_exc(limit=5).replace("\n", "\n    "))
    sys.stdout.flush()
print(f"{len(tests) - failed}/{len(tests)} passed" if not only else f"{failed} failed")
sys.stdout.flush()
os._exit(1 if failed else 0)  # QGIS teardown is irrelevant to the results
