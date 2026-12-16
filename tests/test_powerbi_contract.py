import json
import re

import pytest

import config
from api.models import Channel, Reading, SensorStat, SessionCatalog

MODEL_DIR = config.ROOT / "powerbi" / "tiger-telemetry.SemanticModel" / "definition"
TABLES_DIR = MODEL_DIR / "tables"
PAGES_DIR = config.ROOT / "powerbi" / "tiger-telemetry.Report" / "definition" / "pages"
_GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_FROM_RECORDS = re.compile(r"\{(?P<columns>[^{}]*)\},\s*MissingField\.UseNull")
_QUOTED = re.compile(r'"([^"]+)"')
_MEASURE = re.compile(r"^\tmeasure '(?P<name>[^']+)' =(?P<body>.*?)^\t\tlineageTag:", re.MULTILINE | re.DOTALL)
_TIME_KEY = re.compile(
    r"\b(?:ALL|DISTINCT|SUMMARIZE|SUMMARIZECOLUMNS|TREATAS|VALUES)"
    r"\([^()]*Readings\[(?:t_seconds|ts)\][^()]*\)"
)
_TYPED_STATISTIC = re.compile(r"\b(?:r|rho|p|n)\s*[=<>]\s*[-+]?\d*\.?\d", re.IGNORECASE)

CONTRACT = {
    "Sessions": SessionCatalog,
    "Channels": Channel,
    "Readings": Reading,
    "Stats": SensorStat,
}
DERIVED_IN_POWER_QUERY = {"channel_key"}
SERVER_ONLY = {"loaded_at"}
MIXED_PLATFORM_PAGES = {"Session Deep-Dive"}


def tmdl(table: str) -> str:
    return (TABLES_DIR / f"{table}.tmdl").read_text(encoding="utf-8")


def requested_columns(table: str) -> set[str]:
    match = _FROM_RECORDS.search(tmdl(table))
    assert match, f"{table}.tmdl has no Table.FromRecords column list"
    return set(_QUOTED.findall(match["columns"]))


def partition_count(table: str) -> int:
    return len(re.findall(r"^\tpartition ", tmdl(table), re.MULTILINE))


@pytest.mark.parametrize("table", sorted(CONTRACT))
def test_power_query_requests_only_columns_the_api_serves(table):
    served = set(CONTRACT[table].model_fields)
    assert requested_columns(table) <= served


@pytest.mark.parametrize("table", sorted(CONTRACT))
def test_power_query_requests_every_column_the_api_serves(table):
    served = set(CONTRACT[table].model_fields) - SERVER_ONLY
    assert served <= requested_columns(table)


@pytest.mark.parametrize("table", sorted(CONTRACT))
def test_declared_columns_are_sourced_or_derived(table):
    sourced = set(re.findall(r"sourceColumn: (\S+)", tmdl(table)))
    assert sourced <= requested_columns(table) | DERIVED_IN_POWER_QUERY


@pytest.mark.parametrize("table", ["Channels", "Readings", "Stats"])
def test_no_session_ids_are_hardcoded(table):
    text = tmdl(table)
    assert 'session_id = "' not in text
    assert "sessions/1/sensors" not in text
    assert partition_count(table) == 1


def model_members() -> set[tuple[str, str]]:
    members = set()
    for path in TABLES_DIR.glob("*.tmdl"):
        table = path.stem
        text = path.read_text(encoding="utf-8")
        for name in re.findall(r"^\tmeasure '([^']+)'", text, re.MULTILINE):
            members.add((table, name))
        for name in re.findall(r"^\tmeasure ([A-Za-z_]\w*) =", text, re.MULTILINE):
            members.add((table, name))
        for name in re.findall(r"^\tcolumn '([^']+)'", text, re.MULTILINE):
            members.add((table, name))
        for name in re.findall(r"^\tcolumn ([A-Za-z_]\w*)", text, re.MULTILINE):
            members.add((table, name))
    return members


def visual_files():
    return sorted(PAGES_DIR.glob("*/visuals/*/visual.json"))


def field_references(node, found):
    if isinstance(node, dict):
        for kind in ("Measure", "Column"):
            body = node.get(kind)
            if isinstance(body, dict) and "Property" in body:
                entity = body.get("Expression", {}).get("SourceRef", {}).get("Entity")
                if entity:
                    found.add((entity, body["Property"]))
        for value in node.values():
            field_references(value, found)
    elif isinstance(node, list):
        for value in node:
            field_references(value, found)
    return found


def test_every_visual_reference_resolves_in_the_model():
    known = model_members()
    unresolved = {}
    for path in visual_files():
        page = path.parents[2].name
        refs = field_references(json.loads(path.read_text(encoding="utf-8")), set())
        missing = sorted(refs - known)
        if missing:
            unresolved.setdefault(page, []).extend(missing)
    assert not unresolved, f"visuals reference members the model does not define: {unresolved}"


def test_page_order_matches_the_pages_on_disk():
    order = json.loads((PAGES_DIR / "pages.json").read_text(encoding="utf-8"))["pageOrder"]
    on_disk = {p.parent.name for p in PAGES_DIR.glob("*/page.json")}
    assert set(order) == on_disk
    assert len(order) == len(set(order))


def test_lineage_tags_are_unique_guids():
    tags = []
    for path in TABLES_DIR.glob("*.tmdl"):
        tags += re.findall(r"lineageTag: (\S+)", path.read_text(encoding="utf-8"))
    assert [t for t in tags if not _GUID.match(t)] == []
    assert len(tags) == len(set(tags))


def test_visual_names_are_unique_across_the_report():
    names = [json.loads(p.read_text(encoding="utf-8"))["name"] for p in visual_files()]
    assert len(names) == len(set(names))


def test_session_sort_key_does_not_assume_numeric_ids():
    text = tmdl("Sessions")
    assert "VALUE(Sessions[session_id])" not in text
    assert "column session_no = INT(Sessions[started_at_local] * 86400)" in text


def test_session_labels_use_event_local_time():
    text = tmdl("Sessions")
    assert 'FORMAT(Sessions[started_at_local], "HH:mm:ss")' in text
    assert "started_at_local" in SessionCatalog.model_fields


def test_ev_measures_are_platform_scoped():
    text = tmdl("Channels")
    for measure in ("EV Dead Channels", "EV Channel Rows", "EV Channel Count"):
        body = text.split(f"measure '{measure}'", 1)[1].split("displayFolder", 1)[0]
        assert 'Channels[platform] = "ev-2026"' in body, measure


def test_session_labels_separate_2023_sessions_logged_in_the_same_minute():
    label = tmdl("Sessions").split("column 'Session Label' =", 1)[1].split("\n", 1)[0]
    assert 'IF(Sessions[platform] = "ice-2023", "S" & Sessions[session_id]' in label


def unscoped_time_keys(body: str) -> list[str]:
    return [call for call in _TIME_KEY.findall(body) if "Readings[session_id]" not in call]


def test_measures_never_match_seconds_across_sessions():
    assert unscoped_time_keys("VALUES(Readings[t_seconds])")
    unscoped = {
        match["name"]: calls
        for path in TABLES_DIR.glob("*.tmdl")
        for match in _MEASURE.finditer(path.read_text(encoding="utf-8"))
        if (calls := unscoped_time_keys(match["body"]))
    }
    assert not unscoped, f"t_seconds repeats in every session, so match on session_id too: {unscoped}"


def page_platforms(page: dict) -> set[str]:
    platforms = set()
    for entry in page.get("filterConfig", {}).get("filters", []):
        column = entry.get("field", {}).get("Column", {})
        entity = column.get("Expression", {}).get("SourceRef", {}).get("Entity")
        if (entity, column.get("Property")) != ("Sessions", "platform"):
            continue
        for where in entry.get("filter", {}).get("Where", []):
            for row in where["Condition"]["In"]["Values"]:
                platforms.update(cell["Literal"]["Value"].strip("'") for cell in row)
    return platforms


def test_every_2023_page_is_filtered_to_the_2023_car():
    pages = [json.loads(p.read_text(encoding="utf-8")) for p in PAGES_DIR.glob("*/page.json")]
    scoped = {
        page["displayName"]: page_platforms(page)
        for page in pages
        if not page["displayName"].startswith("EV ")
        and page["displayName"] not in MIXED_PLATFORM_PAGES
    }
    assert scoped
    assert {name: found for name, found in scoped.items() if found != {"ice-2023"}} == {}


def visual_titles():
    for path in visual_files():
        visual = json.loads(path.read_text(encoding="utf-8"))["visual"]
        for title in visual.get("visualContainerObjects", {}).get("title", []):
            yield path.parent.name, title["properties"]["text"]["expr"]["Literal"]["Value"]


def test_visual_titles_do_not_hardcode_statistics():
    titles = dict(visual_titles())
    assert titles
    typed = {name: title for name, title in titles.items() if _TYPED_STATISTIC.search(title)}
    assert not typed, f"a typed statistic goes stale when the data changes: {typed}"
