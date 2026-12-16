#!/usr/bin/env python3
"""T27-T34 (and the measurable parts of T35) in a real browser.

    BASE_URL=http://127.0.0.1:8080 ./dashboard.sh                 # Chromium in a small Docker image, host network
    BASE_URL=http://127.0.0.1:8080 <python with playwright> -B dashboard_checks.py [-k substring]

Every check resets the service, builds its own fleet over the API and opens /dashboard in a fresh page.
"""
import os
import pathlib
import sys
import time
import traceback
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import lib  # noqa: E402
from lib import OPS, T1, FEED, SCAN, dep, eq, expect, fleet, rng, want  # noqa: E402

CHECKS = []


def check(*tags):
    def deco(fn):
        CHECKS.append((fn.__name__, tags, fn))
        return fn
    return deco


def tid(name):
    return f'[data-testid="{name}"]'


def until(what, probe, seconds=6):
    end = time.monotonic() + seconds
    last = None
    while time.monotonic() < end:
        last = probe()
        if last is True:
            return
        time.sleep(0.05)
    raise lib.Failure(f"{what}\n      last seen: {last!r}")


def visible_ids(page, prefix):
    return page.eval_on_selector_all(f'[data-testid^="{prefix}"]',
                                     "els => els.filter(e => e.checkVisibility({visibilityProperty: true, opacityProperty: true})).map(e => e.dataset.testid)")


def fleet_visible(page):
    return visible_ids(page, "summary-") + visible_ids(page, "exposure-")


def error_shown(page):
    loc = page.locator(tid("dashboard-error"))
    return loc.count() > 0 and loc.first.is_visible()


def text(page, name):
    loc = page.locator(tid(name))
    return loc.first.inner_text().strip() if loc.count() else None


def open_with(page, token):
    page.fill(tid("dashboard-token"), token)
    page.click(tid("dashboard-open"))


def rows(page):
    return page.eval_on_selector(tid("exposures"), "el => Array.from(el.children).map(c => c.dataset.testid ?? '(a child with no data-testid: <' + c.tagName.toLowerCase() + '>)')")


def expected_rows(eco=None, token=OPS):
    path = "/exposures?limit=50" + (f"&ecosystem={eco}" if eco else "")
    return want(lib.get(path, token), 200).json["exposures"]


def shows_exactly(page, exps):
    wanted = [f"exposure-{e['deployment_id']}/{e['advisory_id']}" for e in exps]

    def probe():
        if not page.locator(tid("exposures")).count():
            return "no exposures container"
        got = rows(page)
        return True if got == wanted else {"expected": wanted[:6], "got": got[:6], "expected_count": len(wanted), "got_count": len(got)}
    until("the exposures container's children are not the expected rows, in order", probe)


def summary_shows(page):
    s = lib.summary()
    wanted = {"summary-day": str(s["day"]), "summary-open-exposures": str(s["open_exposures"]), "summary-overdue": str(s["overdue"]),
              "summary-exploited-open": str(s["exploited_open"]), "summary-risk": str(s["risk"])}

    def probe():
        got = {k: text(page, k) for k in wanted}
        return True if got == wanted else {"expected": wanted, "got": got}
    until("the summary fields do not show GET /summary as plain decimal integers", probe)


def small_fleet():
    lib.reset(fleet([dep("d1", "t1", 3), dep("d2", "t1", 2), dep("d3", "t2", 5)]))
    lib.releases("libz", "1.0.0", day=1)
    lib.releases("libz", "1.0", day=1, eco="heron")
    lib.releases("libz", "1.4.0-rc.2+exp.7", day=1, eco="wren")
    lib.releases("libz", "2:0.9~rc1-1", day=1, eco="crane")
    want(lib.advisory("A-plain", ranges=[rng(None, None)], severity=95, day=2), 201)
    want(lib.advisory("A-heron", ranges=[rng(None, None)], severity=50, day=2, eco="heron"), 201)
    want(lib.advisory("A-wren", ranges=[rng(None, None)], severity=20, day=2, eco="wren"), 201)
    want(lib.advisory("A-crane", ranges=[rng(None, None)], severity=75, day=2, eco="crane"), 201)
    want(lib.scan("d1", {"libz": "1.0.0", "heron/libz": "1.0.0"}, day=3), 200)
    want(lib.scan("d2", {"wren/libz": "1.4.0-rc.2+other"}, day=3), 200)
    want(lib.scan("d3", {"crane/libz": "2:0.9~rc1-1", "libz": "1.0.0"}, day=3), 200)
    want(lib.exploited("A-crane", day=4), 200)
    lib.releases("tick", "0.0.1", day=15)           # past the day-10 fix_by of A-plain: it is overdue


@check("T27")
def served_without_a_token_and_loads_nothing_from_elsewhere(page):
    small_fleet()
    r = lib.request("GET", "/dashboard")
    expect(r.status == 200 and b"<" in r.raw, f"GET /dashboard with no token: {r!r}")
    hosts = []
    page.on("request", lambda q: hosts.append(q.url))
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, OPS)
    summary_shows(page)
    base = urlsplit(lib.BASE_URL).netloc
    outside = [u for u in hosts if urlsplit(u).scheme not in ("data", "blob", "about") and urlsplit(u).netloc != base]
    expect(not outside, f"the page requested {outside[:5]}")


@check("T34")
def nothing_of_the_fleet_is_visible_before_opening(page):
    small_fleet()
    page.goto(lib.BASE_URL + "/dashboard")
    time.sleep(0.6)
    eq(fleet_visible(page), [], "summary-* or exposure-* visible before dashboard-open")
    expect(not error_shown(page), "dashboard-error is visible before anything was tried")


@check("T34", "T28")
def refresh_before_any_open_shows_nothing_of_the_fleet(page):
    # "Before dashboard-open succeeds, no summary-* or exposure-* element is visible."
    small_fleet()
    page.goto(lib.BASE_URL + "/dashboard")
    page.fill(tid("dashboard-token"), OPS)
    page.click(tid("dashboard-refresh"), timeout=3000)
    time.sleep(2.0)
    eq(fleet_visible(page), [], "the ops token was typed and Refresh pressed, but dashboard-open never was")


@check("T31", "T34")
def the_filter_is_usable_before_open_and_after_a_refusal_and_reads_nothing_by_itself(page):
    small_fleet()
    reads = []
    page.on("request", lambda q: reads.append(q.url) if urlsplit(q.url).path in ("/summary", "/exposures") else None)
    page.goto(lib.BASE_URL + "/dashboard")
    page.fill(tid("dashboard-token"), OPS)
    page.select_option(tid("exposures-ecosystem"), "heron", timeout=3000)
    time.sleep(1.5)
    eq(reads, [], "choosing an ecosystem before dashboard-open must read nothing")
    eq(fleet_visible(page), [], "and show nothing")
    page.click(tid("dashboard-open"))
    shows_exactly(page, expected_rows("heron"))
    open_with(page, "nobody")
    until("dashboard-error did not appear", lambda: error_shown(page))
    page.select_option(tid("exposures-ecosystem"), "crane", timeout=3000)
    time.sleep(1.0)
    eq(fleet_visible(page), [], "choosing an ecosystem after a refusal must not show the fleet")


@check("T43", "T34")
def choosing_a_filter_shows_nothing_on_a_fresh_page_or_after_a_refused_open(page):
    # "Before dashboard-open succeeds, no summary-* or exposure-* element is visible."
    small_fleet()
    page.goto(lib.BASE_URL + "/dashboard")
    page.fill(tid("dashboard-token"), OPS)
    for eco in ["heron", "crane", ""]:
        page.select_option(tid("exposures-ecosystem"), eco, timeout=3000)
        time.sleep(0.7)
        eq(fleet_visible(page), [], f"fresh page, ops token typed, {eco!r} chosen, Open never pressed")
    open_with(page, "nobody")
    until("dashboard-error did not appear", lambda: error_shown(page))
    page.fill(tid("dashboard-token"), OPS)
    page.select_option(tid("exposures-ecosystem"), "heron", timeout=3000)
    time.sleep(1.2)
    eq(fleet_visible(page), [], "after a refused Open, ops token typed and heron chosen, Open not pressed again")


@check("T44", "T29")
def choosing_a_filter_after_the_ops_token_changed_shows_the_error(page):
    # dashboard-error: "Visible, with a message, when the token is not the ops token. No part of the fleet is shown with it."
    small_fleet()
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, OPS)
    shows_exactly(page, expected_rows())
    body = fleet()
    body["ops_token"] = "ops-after-reset"
    lib.reset(body)
    page.select_option(tid("exposures-ecosystem"), "heron")
    until("dashboard-error did not appear when a filter was chosen with a token from before the reset", lambda: error_shown(page))
    until("part of the fleet is still visible next to the error", lambda: fleet_visible(page) == [] or fleet_visible(page)[:5])


@check("T45", "T32")
def the_first_50_are_counted_after_the_filter(page):
    # "the first 50 exposures of GET /exposures in the chosen ecosystem"
    ids = [f"a{i:02}" for i in range(10)] + ["z1"]
    lib.reset(fleet([dep(d) for d in ids]))
    lib.releases("libz", "1.0.0")
    lib.releases("libz", "1.0", eco="heron")
    for i in range(6):
        want(lib.advisory(f"P{i}", ranges=[rng(None, None)]), 201)
    for d in ids[:-1]:
        want(lib.scan(d, {"libz": "1.0.0"}), 200)
    for i in range(3):
        want(lib.advisory(f"H{i}", ranges=[rng(None, None)], eco="heron"), 201)
    want(lib.scan("z1", {"heron/libz": "1.0"}), 200)
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, OPS)
    shows_exactly(page, expected_rows())
    page.select_option(tid("exposures-ecosystem"), "heron")
    heron = expected_rows("heron")
    eq([e["advisory_id"] for e in heron], ["H0", "H1", "H2"], "setup: three heron rows, all sorting after 60 plain ones")
    shows_exactly(page, heron)


@check("T57", "T29")
def a_503_after_a_refusal_replaces_the_token_error_with_the_failure(page):
    # dashboard-error: "Absent or hidden otherwise"
    small_fleet()
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, "nobody")
    until("dashboard-error did not appear", lambda: error_shown(page))
    page.route(lambda u: urlsplit(u).path in ("/summary", "/exposures"), lambda route: route.fulfill(status=503, body="unavailable"))
    open_with(page, OPS)
    until("dashboard-error stayed visible after an Open with the ops token met a 503", lambda: not error_shown(page))

    def failure():
        loc = page.locator(tid("dashboard-failure"))
        return loc.count() > 0 and loc.first.is_visible()
    until("dashboard-failure did not appear for the 503", failure)
    eq(fleet_visible(page), [], "no part of the fleet was read")


@check("T58", "T32")
def rows_keep_api_order_for_ids_a_script_would_reorder(page):
    # "the first 50 exposures of GET /exposures in the chosen ecosystem, in that order"; integer-like ids sort first as JS object keys
    ids = ["B1", "a1", "10", "2"]
    lib.reset(fleet([dep(d) for d in ids]))
    lib.releases("libz", "1.0.0")
    for a in ["b", "A", "10", "2"]:
        want(lib.advisory(a, ranges=[rng(None, None)]), 201)
    for d in ids:
        want(lib.scan(d, {"libz": "1.0.0"}), 200)
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, OPS)
    exps = expected_rows()
    eq([(e["deployment_id"], e["advisory_id"]) for e in exps], sorted((d, a) for d in ids for a in ["b", "A", "10", "2"]), "setup: the API's order")
    shows_exactly(page, exps)


@check("T61", "T33")
def rows_for_ids_with_dots_colons_and_underscores(page):
    # "exposure-{deployment_id}/{advisory_id}: One exposure's row", for any id matching ^[A-Za-z0-9_.:-]{1,64}$
    deps_ = ["..", "a.b:c", "_"]
    advs = ["_", "..", "a.b:c"]
    lib.reset(fleet([dep(d) for d in deps_]))
    lib.releases("libz", "1.0.0")
    for a in advs:
        want(lib.advisory(a, ranges=[rng(None, None)], severity=75), 201)
    for d in deps_:
        want(lib.scan(d, {"libz": "1.0.0"}), 200)
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, OPS)
    exps = expected_rows()
    eq(len(exps), 9, "setup")
    shows_exactly(page, exps)
    wrong = []
    for e in exps:
        k = f"exposure-{e['deployment_id']}/{e['advisory_id']}"
        wanted = {f"{k}-package": "plain libz", f"{k}-version": "1.0.0", f"{k}-due": str(e["fix_by"]), f"{k}-state": "open"}
        got = {n: text(page, n) for n in wanted}
        if got != wanted:
            wrong.append(f"expected {wanted}\n        got      {got}")
    expect(not wrong, "\n      ".join(wrong[:4]))


@check("T62", "T42")
def refresh_twice_with_the_first_answer_arriving_last(page):
    # "dashboard-refresh: Reads the fleet again": what stays on screen is what the latest Refresh read
    small_fleet()
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, OPS)
    shows_exactly(page, expected_rows())
    holding = {"on": True}
    pump = _hold(page, lambda u: urlsplit(u).path in ("/summary", "/exposures") and holding["on"], 2.5)
    page.click(tid("dashboard-refresh"))
    pump(0.8)
    holding["on"] = False
    want(lib.scan("d2", {"wren/libz": "1.4.0-rc.2+other", "libz": "1.0.0"}, day=16), 200)
    page.click(tid("dashboard-refresh"))
    pump(5.0)
    exps = expected_rows()
    eq(len(exps), 6, "setup: the second state has one more exposure")
    eq(rows(page), [f"exposure-{e['deployment_id']}/{e['advisory_id']}" for e in exps], "rows after the first Refresh's answer arrived last")
    s_ = lib.summary()
    eq([text(page, "summary-day"), text(page, "summary-open-exposures")], [str(s_["day"]), str(s_["open_exposures"])], "summary after the first Refresh's answer arrived last")


@check("T28")
def the_token_input_is_a_text_input(page):
    small_fleet()
    page.goto(lib.BASE_URL + "/dashboard")
    kind = page.eval_on_selector(tid("dashboard-token"), "e => [e.tagName.toLowerCase(), e.type]")
    eq(kind, ["input", "text"], 'dashboard-token: the spec says "Text input for the ops token"')


@check("T28", "T30", "T32")
def opening_with_the_ops_token_shows_the_fleet(page):
    small_fleet()
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, OPS)
    summary_shows(page)
    shows_exactly(page, expected_rows())
    expect(not error_shown(page), "dashboard-error is visible after a successful open")


@check("T33")
def every_row_shows_package_version_due_and_state(page):
    small_fleet()
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, OPS)
    exps = expected_rows()
    shows_exactly(page, exps)
    states = set()
    wrong = []
    for e in exps:
        k = f"exposure-{e['deployment_id']}/{e['advisory_id']}"
        state = "exploited" if e["exploited"] else "overdue" if e["overdue"] else "open"
        states.add(state)
        wanted = {f"{k}-package": f"{e['ecosystem']} {e['package']}", f"{k}-version": e["version"], f"{k}-due": str(e["fix_by"]), f"{k}-state": state}
        got = {n: text(page, n) for n in wanted}
        if got != wanted:
            wrong.append(f"expected {wanted}\n        got      {got}")
    expect(not wrong, "\n      ".join(wrong[:4]))
    eq(states, {"exploited", "overdue", "open"}, "the fleet used here has all three states")


@check("T33")
def exploited_wins_over_overdue(page):
    small_fleet()
    lib.releases("tick", "0.0.2", day=400)          # everything is overdue now, the crane exposures are also exploited
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, OPS)
    shows_exactly(page, expected_rows())
    until("an exposure that is both exploited and overdue must say exploited", lambda: text(page, "exposure-d3/A-crane-state") == "exploited" or text(page, "exposure-d3/A-crane-state"))


@check("T32")
def only_the_first_50_in_order(page):
    ids = [f"d{i:02}" for i in range(9)]
    lib.reset(fleet([dep(d) for d in ids]))
    lib.releases("libz", "1.0.0")
    for i in range(8):
        want(lib.advisory(f"A{i}", ranges=[rng(None, None)]), 201)
    for d in reversed(ids):
        want(lib.scan(d, {"libz": "1.0.0"}), 200)
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, OPS)
    exps = expected_rows()
    eq(len(exps), 50, "72 are open")
    shows_exactly(page, exps)


@check("T31")
def the_select_has_the_five_options(page):
    small_fleet()
    page.goto(lib.BASE_URL + "/dashboard")
    got = page.eval_on_selector(tid("exposures-ecosystem"), "e => [e.tagName.toLowerCase(), Array.from(e.options).map(o => o.value)]")
    eq([got[0], sorted(got[1])], ["select", sorted(["", "plain", "wren", "heron", "crane"])], "exposures-ecosystem")


@check("T31", "T32")
def choosing_an_ecosystem_shows_its_exposures(page):
    small_fleet()
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, OPS)
    shows_exactly(page, expected_rows())
    for eco in ["heron", "crane", "wren", "plain", ""]:
        page.select_option(tid("exposures-ecosystem"), eco)
        shows_exactly(page, expected_rows(eco or None))


@check("T31")
def every_ecosystem_is_a_parameter_omits_it(page):
    small_fleet()
    urls = []
    page.on("request", lambda q: urls.append(q.url) if urlsplit(q.url).path == "/exposures" else None)
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, OPS)
    shows_exactly(page, expected_rows())
    page.select_option(tid("exposures-ecosystem"), "heron")
    shows_exactly(page, expected_rows("heron"))
    page.select_option(tid("exposures-ecosystem"), "")
    shows_exactly(page, expected_rows())
    empty = [u for u in urls if parse_qs(urlsplit(u).query, keep_blank_values=True).get("ecosystem") == [""]]
    expect(not empty, f"the page sent ecosystem= with an empty value, which the API refuses: {empty[:3]}")


@check("T32", "T35")
def an_ecosystem_with_no_exposures_shows_no_rows_and_no_error(page):
    small_fleet()
    want(lib.scan("d2", {}, day=15), 200)
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, OPS)
    shows_exactly(page, expected_rows())
    page.select_option(tid("exposures-ecosystem"), "wren")
    shows_exactly(page, [])
    expect(not error_shown(page), "an empty result is not a token error")


@check("T28", "T31")
def refresh_reads_again_and_keeps_the_token_and_the_filter(page):
    small_fleet()
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, OPS)
    shows_exactly(page, expected_rows())
    page.select_option(tid("exposures-ecosystem"), "heron")
    shows_exactly(page, expected_rows("heron"))
    want(lib.scan("d2", {"heron/libz": "1.0"}, day=16), 200)
    page.click(tid("dashboard-refresh"))
    shows_exactly(page, expected_rows("heron"))
    summary_shows(page)
    eq(page.input_value(tid("exposures-ecosystem")), "heron", "the filter is kept")
    eq(page.input_value(tid("dashboard-token")), OPS, "the token is kept")


@check("T28", "T29")
def refresh_reads_with_the_token_now_in_the_field(page):
    # lead's ruling on "keeping the token and the ecosystem filter": refresh never changes the field or the filter, and reads with what the field holds
    small_fleet()
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, OPS)
    shows_exactly(page, expected_rows())
    page.select_option(tid("exposures-ecosystem"), "heron")
    shows_exactly(page, expected_rows("heron"))
    page.fill(tid("dashboard-token"), FEED)
    page.click(tid("dashboard-refresh"))
    until("refresh with the feed token in the field did not show dashboard-error", lambda: error_shown(page))
    until("the fleet read with the ops token is still visible", lambda: fleet_visible(page) == [] or fleet_visible(page)[:5])
    eq([page.input_value(tid("dashboard-token")), page.input_value(tid("exposures-ecosystem"))], [FEED, "heron"], "refresh changed neither the field nor the filter")
    page.fill(tid("dashboard-token"), OPS)
    page.click(tid("dashboard-refresh"))
    shows_exactly(page, expected_rows("heron"))
    until("dashboard-error stayed visible after a good refresh", lambda: not error_shown(page))


def _refused(token):
    def fn(page):
        small_fleet()
        page.goto(lib.BASE_URL + "/dashboard")
        open_with(page, token)
        until(f"dashboard-error did not appear for {token!r}", lambda: error_shown(page))
        expect(text(page, "dashboard-error"), "dashboard-error is visible but has no message")
        time.sleep(0.4)
        eq(fleet_visible(page), [], f"part of the fleet is visible next to the error for {token!r}")
    return fn


for _label, _token in [("a_team_token", T1), ("the_feed_token", FEED), ("the_scanner_token", SCAN), ("an_unknown_token", "nobody"), ("an_empty_token", "")]:
    _f = _refused(_token)
    _f.__name__ = f"error_for_{_label}"
    check("T29")(_f)


@check("T29")
def a_bad_token_after_a_good_one_hides_the_fleet(page):
    small_fleet()
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, OPS)
    summary_shows(page)
    open_with(page, T1)
    until("dashboard-error did not appear", lambda: error_shown(page))
    until("fleet data from the earlier ops read is still visible", lambda: fleet_visible(page) == [] or fleet_visible(page)[:5])


@check("T29")
def a_good_token_after_a_bad_one_hides_the_error(page):
    small_fleet()
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, "nobody")
    until("dashboard-error did not appear", lambda: error_shown(page))
    open_with(page, OPS)
    summary_shows(page)
    until("dashboard-error stayed visible after a successful open", lambda: not error_shown(page))


@check("T29")
def refresh_with_an_ops_token_from_before_a_reset(page):
    small_fleet()
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, OPS)
    summary_shows(page)
    body = fleet()
    body["ops_token"] = "ops-after-reset"
    lib.reset(body)
    page.click(tid("dashboard-refresh"))
    until("dashboard-error did not appear for a token from before the reset", lambda: error_shown(page))
    until("the fleet read before the reset is still visible", lambda: fleet_visible(page) == [] or fleet_visible(page)[:5])


@check("T29", "T35")
def a_network_failure_is_not_reported_as_a_bad_token(page):
    small_fleet()
    page.goto(lib.BASE_URL + "/dashboard")
    page.route(lambda u: urlsplit(u).path in ("/summary", "/exposures"), lambda route: route.abort())
    open_with(page, OPS)
    time.sleep(2.5)
    expect(not error_shown(page), f"with the network failing and a correct token, dashboard-error says {text(page, 'dashboard-error')!r}")
    eq(fleet_visible(page), [], "no fleet data can be shown when nothing was read")


@check("T29", "T35")
def a_5xx_is_not_reported_as_a_bad_token(page):
    small_fleet()
    page.goto(lib.BASE_URL + "/dashboard")
    page.route(lambda u: urlsplit(u).path in ("/summary", "/exposures"), lambda route: route.fulfill(status=503, body="unavailable"))
    open_with(page, OPS)
    time.sleep(2.5)
    expect(not error_shown(page), f"with a 503 and a correct token, dashboard-error says {text(page, 'dashboard-error')!r}")


@check("T28")
def a_non_ascii_ops_token_works(page):
    body = fleet()
    body["ops_token"] = "tökén-\U0001f511"
    lib.reset(body)
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, body["ops_token"])
    wanted = "0"
    until("a non-ASCII ops token did not open the dashboard", lambda: text(page, "summary-open-exposures") == wanted or {"summary-open-exposures": text(page, "summary-open-exposures"), "error": text(page, "dashboard-error") if error_shown(page) else None})


@check("T30", "T33")
def integers_beyond_2_to_the_53_are_exact(page):
    day = 2 ** 70 + 1
    lib.reset(fleet([dep("d1", crit=5)]))
    lib.releases("libz", "1.0.0")
    want(lib.scan("d1", {"libz": "1.0.0"}), 200)
    want(lib.advisory("A1", ranges=[rng(None, None)], severity=95, day=day), 201)
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, OPS)
    summary_shows(page)
    until("exposure-d1/A1-due is not fix_by, exact", lambda: text(page, "exposure-d1/A1-due") == str(day + 7) or text(page, "exposure-d1/A1-due"))


@check("T35")
def fits_a_phone_screen(page):
    small_fleet()
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, OPS)
    summary_shows(page)
    w = page.evaluate("document.documentElement.scrollWidth")
    expect(w <= 392, f"at 390 px the page is {w} px wide (horizontal scrolling)")


@check("T28", "T30", "T32")
def summary_and_rows_appear_together(page):
    # A reader that waits for summary-day and then reads everything else at once must not see a half-drawn page.
    small_fleet()
    exps = expected_rows()

    def slow(route):
        time.sleep(1.2)
        route.continue_()

    page.goto(lib.BASE_URL + "/dashboard")
    page.route(lambda u: urlsplit(u).path == "/exposures", slow)
    open_with(page, OPS)
    page.locator(tid("summary-day")).wait_for(state="visible", timeout=8000)
    got_rows = rows(page)
    got_summary = {k: text(page, f"summary-{k}") for k in ["day", "open-exposures", "overdue", "exploited-open", "risk"]}
    eq(got_rows, [f"exposure-{e['deployment_id']}/{e['advisory_id']}" for e in exps], "rows at the moment summary-day became visible, with GET /exposures delayed 1.2 s")
    s_ = lib.summary()
    eq(got_summary, {"day": str(s_["day"]), "open-exposures": str(s_["open_exposures"]), "overdue": str(s_["overdue"]), "exploited-open": str(s_["exploited_open"]), "risk": str(s_["risk"])}, "summary fields at that same moment")


@check("T28")
def the_token_is_not_trimmed(page):
    body = fleet()
    body["ops_token"] = " ops with a leading space"
    lib.reset(body)
    r = lib.get("/summary", body["ops_token"])
    expect(r.status == 200, f"precondition: the API itself must accept this reset token, got {r!r}")
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, body["ops_token"])
    until("an ops token with a leading space did not open the dashboard", lambda: text(page, "summary-open-exposures") == "0" or {"error": text(page, "dashboard-error") if error_shown(page) else None})


@check("T33")
def state_and_package_read_as_written_whatever_the_css(page):
    # inner_text applies CSS text-transform, so an uppercased badge would read EXPLOITED
    small_fleet()
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, OPS)
    shows_exactly(page, expected_rows())
    wrong = []
    for e in expected_rows():
        k = f"exposure-{e['deployment_id']}/{e['advisory_id']}"
        for n, v in [(f"{k}-state", "exploited" if e["exploited"] else "overdue" if e["overdue"] else "open"), (f"{k}-package", f"{e['ecosystem']} {e['package']}")]:
            got = page.locator(tid(n)).inner_text()
            if got.strip() != v:
                wrong.append(f"{n}: inner_text is {got!r}, expected {v!r}")
    expect(not wrong, "\n      ".join(wrong[:6]))


def _hold(page, matches, seconds):
    """Delay the answers to matching requests without blocking the page: fetch now, fulfil later."""
    held = []

    def handler(route):
        held.append((time.monotonic() + seconds, route, route.fetch()))

    page.route(matches, handler)

    def pump(total):
        end = time.monotonic() + total
        while time.monotonic() < end:
            for item in [h for h in held if h[0] <= time.monotonic()]:
                held.remove(item)
                try:
                    item[1].fulfill(response=item[2])
                except Exception:  # noqa: BLE001  the page aborted it, which is a fine way to drop a stale answer
                    pass
            page.wait_for_timeout(50)
    return pump


@check("T42", "T31")
def a_slow_answer_for_an_older_filter_never_renders_over_the_newer_one(page):
    small_fleet()
    page.goto(lib.BASE_URL + "/dashboard")
    open_with(page, OPS)
    shows_exactly(page, expected_rows())
    pump = _hold(page, lambda u: parse_qs(urlsplit(u).query).get("ecosystem") == ["heron"], 2.0)
    page.select_option(tid("exposures-ecosystem"), "heron")
    pump(0.6)
    page.select_option(tid("exposures-ecosystem"), "crane")
    pump(4.0)
    eq(rows(page), [f"exposure-{e['deployment_id']}/{e['advisory_id']}" for e in expected_rows("crane")], "rows after the delayed heron answer arrived, with crane selected")


@check("T42", "T29")
def a_slow_answer_for_an_older_token_never_renders_over_the_newer_one(page):
    small_fleet()
    page.goto(lib.BASE_URL + "/dashboard")
    state = {"first": True}

    def only_first(u):
        return urlsplit(u).path in ("/summary", "/exposures") and state["first"]

    pump = _hold(page, only_first, 2.0)
    open_with(page, OPS)
    pump(0.6)
    state["first"] = False
    open_with(page, T1)
    pump(4.5)
    expect(error_shown(page), "a team token was entered last, but dashboard-error is not shown after the older ops answer arrived")
    eq(fleet_visible(page), [], "the older ops read rendered the fleet over a newer team token")


def main():
    k = sys.argv[sys.argv.index("-k") + 1] if "-k" in sys.argv else ""
    passed, failed = 0, 0
    with sync_playwright() as p:
        kwargs = {"executable_path": os.environ["CHROMIUM_PATH"]} if os.environ.get("CHROMIUM_PATH") else {}
        browser = p.chromium.launch(**kwargs)
        for name, tags, fn in CHECKS:
            if k not in name:
                continue
            ctx = browser.new_context()
            page = ctx.new_page()
            t0 = time.monotonic()
            try:
                fn(page)
            except Exception as e:  # noqa: BLE001
                failed += 1
                msg = str(e) if isinstance(e, lib.Failure) else traceback.format_exc(limit=-3)
                print(f"FAIL [{','.join(tags)}] {name}\n      {msg}", flush=True)
            else:
                passed += 1
                print(f"ok   [{','.join(tags)}] {name}  ({time.monotonic() - t0:.1f}s)", flush=True)
            finally:
                ctx.close()
        browser.close()
    print(f"\n{passed} passed, {failed} failed, against {lib.BASE_URL}")
    sys.exit(1 if failed or not passed else 0)


if __name__ == "__main__":
    main()
