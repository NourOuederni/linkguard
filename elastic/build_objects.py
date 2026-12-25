"""Generates kibana_objects.ndjson (data view + 18 visualizations + the LinkGuard dashboard).
Run:  python build_objects.py      (the generated file is already included)"""
import json
IDX = "linkguard-events"
COLORS = {"vis": {"colors": {"LOS": "#54B399", "NLOS": "#E7664C", "clear": "#54B399", "blocked": "#E7664C", "true": "#54B399", "false": "#E7664C"}}}
objs = []


def terms(i, field, schema, size=10, order_by="1"):
    return dict(id=str(i), enabled=True, type="terms", schema=schema, params=dict(
        field=field, orderBy=order_by, order="desc", size=size, otherBucket=False, otherBucketLabel="Other", missingBucket=False, missingBucketLabel="Missing"))


def date_hist(i):
    return dict(id=str(i), enabled=True, type="date_histogram", schema="segment", params=dict(
        field="@timestamp", useNormalizedEsInterval=True, scaleMetricValues=False, interval="auto", drop_partials=False, min_doc_count=1, extended_bounds={}))


def metric_agg(kind, field=None):
    return dict(id="1", enabled=True, type=kind, schema="metric", params={"field": field} if field else {})


def add(vid, title, query, vis_type, aggs, params, colors=True):
    state = dict(title=title, type=vis_type, aggs=aggs, params=params)
    objs.append(dict(id=vid, type="visualization", attributes=dict(
        title=title, visState=json.dumps(state), uiStateJSON=json.dumps(COLORS if colors else {}), description="", version=1,
        kibanaSavedObjectMeta=dict(searchSourceJSON=json.dumps(dict(query=dict(query=query, language="kuery"), filter=[], indexRefName="kibanaSavedObjectMeta.searchSourceJSON.index")))),
        references=[dict(name="kibanaSavedObjectMeta.searchSourceJSON.index", type="index-pattern", id=IDX)]))
    return vid


def metric(vid, title, query, agg):
    return add(vid, title, query, "metric", [agg], dict(addTooltip=True, addLegend=False, type="metric", metric=dict(
        percentageMode=False, useRanges=False, colorSchema="Green to Red", metricColorMode="None", colorsRange=[dict(**{"from": 0, "to": 10000000})],
        labels=dict(show=True), invertColors=False, style=dict(bgFill="#000", bgColor=False, labelColor=False, subText="", fontSize=48))), colors=False)


def pie(vid, title, query, field):
    return add(vid, title, query, "pie", [metric_agg("count"), terms(2, field, "segment", 8)], dict(
        type="pie", addTooltip=True, addLegend=True, legendPosition="right", isDonut=True, labels=dict(show=True, values=True, last_level=True, truncate=100)))


def table(vid, title, query, field, size=10):
    return add(vid, title, query, "table", [metric_agg("count"), terms(2, field, "bucket", size)], dict(
        perPage=10, showPartialRows=False, showMetricsAtAllLevels=False, showTotal=False, showToolbar=True, totalFunc="sum", percentageCol="", autoFitRowToContent=False), colors=False)


def xy(vid, title, query, seg, metric_a, group=None, kind="histogram", mode="stacked", ylabel="Count"):
    aggs = [metric_a, seg] + ([group] if group else [])
    return add(vid, title, query, kind, aggs, dict(
        type=kind, grid=dict(categoryLines=False),
        categoryAxes=[dict(id="CategoryAxis-1", type="category", position="bottom", show=True, style={}, scale=dict(type="linear"), labels=dict(show=True, filter=True, truncate=100), title={})],
        valueAxes=[dict(id="ValueAxis-1", name="LeftAxis-1", type="value", position="left", show=True, style={}, scale=dict(type="linear", mode="normal"),
                        labels=dict(show=True, rotate=0, filter=False, truncate=100), title=dict(text=ylabel))],
        seriesParams=[dict(show=True, type=kind, mode=mode, data=dict(label=ylabel, id="1"), valueAxis="ValueAxis-1", drawLinesBetweenPoints=True, lineWidth=2, showCircles=kind == "line")],
        addTooltip=True, addLegend=True, legendPosition="right", times=[], addTimeMarker=False, labels=dict(show=False),
        thresholdLine=dict(show=False, value=10, width=1, style="full", color="#E7664C")))


PRED = "event_type:prediction"; API = 'event_type:api_request and (path:"/api/predict" or path:"/api/predict/batch")'
ids = {}
ids["checks"] = metric("lg-checks", "Readings checked", PRED, metric_agg("count"))
ids["latency"] = metric("lg-latency", "Avg prediction latency (ms)", API, metric_agg("avg", "latency_ms"))
ids["sessions"] = metric("lg-sessions", "Distinct user sessions", "", metric_agg("cardinality", "session_id"))
ids["batches"] = metric("lg-batches", "CSV uploads", "event_type:batch", metric_agg("count"))
ids["blocked"] = metric("lg-blocked", "Share of blocked paths (0-1)", PRED, metric_agg("avg", "is_nlos"))
ids["feedback"] = metric("lg-feedback", "User feedback received", "event_type:feedback", metric_agg("count"))
ids["timeline"] = xy("lg-timeline", "Checks over time by verdict", PRED, date_hist(2), metric_agg("count"), terms(3, "label", "group", 5))
ids["verdict"] = pie("lg-verdict", "Verdicts", PRED, "label")
ids["model"] = pie("lg-model", "Model used (quick = scalar, pulse = full)", PRED, "model")
ids["usage"] = table("lg-usage", "What users do in the UI", "event_type:ui", "ui_event", 15)
ids["source"] = pie("lg-source", "Single check vs CSV upload", PRED, "source")
ids["correct"] = pie("lg-correct", "Was the model right? (user feedback)", "event_type:feedback", "model_was_correct")
ids["views"] = table("lg-views", "Pages opened", "event_type:ui and ui_event:view_open", "ui_view", 10)
ids["range"] = xy("lg-range", "Measured range by verdict (m)", PRED, dict(id="2", enabled=True, type="histogram", schema="segment", params=dict(
    field="range_m", interval=1, used_interval="1", min_doc_count=False, has_extended_bounds=False, extended_bounds=dict(min="", max=""))),
    metric_agg("count"), terms(3, "label", "group", 5), ylabel="Readings")
ids["lat_t"] = xy("lg-latency-time", "Prediction latency over time (avg ms)", API, date_hist(2), metric_agg("avg", "latency_ms"), kind="line", mode="normal", ylabel="ms")
ids["tags"] = table("lg-tags", "Top tags / uploaded files", PRED, "tag", 10)
ids["browsers"] = table("lg-browsers", "Browsers and clients", "event_type:api_request", "browser", 8)
ids["status"] = pie("lg-status", "API responses by status class", "event_type:api_request", "status_class")

L = [("checks", 0, 0, 8, 8), ("latency", 8, 0, 8, 8), ("sessions", 16, 0, 8, 8), ("batches", 24, 0, 8, 8), ("blocked", 32, 0, 8, 8), ("feedback", 40, 0, 8, 8),
     ("timeline", 0, 8, 28, 14), ("verdict", 28, 8, 10, 14), ("model", 38, 8, 10, 14),
     ("usage", 0, 22, 16, 14), ("source", 16, 22, 10, 14), ("correct", 26, 22, 10, 14), ("views", 36, 22, 12, 14),
     ("range", 0, 36, 24, 14), ("lat_t", 24, 36, 24, 14),
     ("tags", 0, 50, 18, 12), ("browsers", 18, 50, 16, 12), ("status", 34, 50, 14, 12)]
panels, refs = [], []
for n, (k, x, y, w, h) in enumerate(L, 1):
    panels.append(dict(version="8.13.4", type="visualization", gridData=dict(x=x, y=y, w=w, h=h, i=str(n)), panelIndex=str(n), embeddableConfig={}, panelRefName=f"panel_{n}"))
    refs.append(dict(name=f"panel_{n}", type="visualization", id=ids[k]))
objs.append(dict(id="linkguard-dashboard", type="dashboard", attributes=dict(
    title="LinkGuard – live usage", description="What users do with LinkGuard, verdicts, model usage and API health. Auto-refreshes every 5 s.",
    panelsJSON=json.dumps(panels), optionsJSON=json.dumps(dict(useMargins=True, syncColors=True, syncCursor=True, syncTooltips=False, hidePanelTitles=False)),
    timeRestore=True, timeFrom="now-1h", timeTo="now", refreshInterval=dict(pause=False, value=5000), version=1,
    kibanaSavedObjectMeta=dict(searchSourceJSON=json.dumps(dict(query=dict(query="", language="kuery"), filter=[])))), references=refs))
objs.insert(0, dict(id=IDX, type="index-pattern", attributes=dict(title=IDX + "*", timeFieldName="@timestamp"), references=[]))

with open(__file__.replace("build_objects.py", "kibana_objects.ndjson"), "w") as f:
    f.write("\n".join(json.dumps(o) for o in objs) + "\n")
print(len(objs), "saved objects written")
