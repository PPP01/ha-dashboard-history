"""The dashboard check: what it reports, what it suggests, what a fix changes."""

import copy

import pytest

import checkup
import restore
from analyze import find_removed, plan_undo


def view(title=None, path=None, cards=()):
    made = {"cards": [{"type": "tile", "entity": entity} for entity in cards]}
    if title is not None:
        made["title"] = title
    if path is not None:
        made["path"] = path
    return made


def board(*views):
    return {"views": list(views)}


def found(config):
    return [(hint.rule, hint.view, hint.suggestion) for hint in checkup.find_hints(config)]


def test_a_view_without_a_path_is_reported_even_when_it_is_the_only_one():
    assert found(board(view("Home"))) == [("missing_path", 0, "home")]
    assert found(board(view("Home", ""))) == [("missing_path", 0, "home")]


def test_only_the_later_view_of_a_shared_path_is_reported():
    assert found(board(view("A", "x"), view("B", "x"), view("C", "x"))) == [
        ("duplicate_path", 1, "b"), ("duplicate_path", 2, "c"),
    ]


@pytest.mark.parametrize("config", [
    {}, {"views": None}, {"views": []}, {"views": "odd"}, {"strategy": {"type": "map"}},
    board(view("A", "a")), board(view("A", 12)), board(view("A", ["odd"])),
])
def test_nothing_to_report(config):
    assert found(config) == []


def test_no_path_is_what_the_undo_core_takes_for_none():
    # analyze/model.py names a view by `view.get("path") or its position`.
    for path in (None, 0):
        assert found({"views": [{"title": "Home", "path": path}]}) == [("missing_path", 0, "home")]


def test_a_view_of_sections_is_a_view_like_any_other():
    sections = {"type": "sections", "title": "Home", "sections": [{"cards": []}], "badges": []}
    assert found({"views": [sections]}) == [("missing_path", 0, "home")]


def test_an_entry_that_is_no_view_is_skipped_but_counted():
    assert found({"views": ["odd", view("Home")]}) == [("missing_path", 1, "home")]


@pytest.mark.parametrize(("title", "expected"), [
    ("Küche & Bad", "kueche-bad"), ("Straße", "strasse"), ("Café", "cafe"),
    ("  -- Büro --  ", "buero"), ("2026", "view-2026"), (2026, "view-2026"),
    ("🏠", "view-4"), ("", "view-4"), (None, "view-4"), ("---", "view-4"),
    ("Übersicht", "uebersicht"), ("α", "view-4"),
    ("hass unused entities", "hass-unused-entities-2"),
])
def test_the_suggestion_comes_from_the_title(title, expected):
    assert checkup.suggest_path(title, 3, set()) == expected
    assert checkup.path_error(expected) is None


def test_two_views_of_one_name_get_two_paths():
    assert [h[2] for h in found(board(view("Home"), view("Home")))] == ["home", "home-2"]
    assert [h[2] for h in found(board(view("Home"), view("X", "home"), view("Y", "home-2")))] == ["home-3"]
    assert [h[2] for h in found(board(view("X", "x"), view("X", "x")))] == ["x-2"]


@pytest.mark.parametrize("path", ["", "a b", "a/b", "ä", "12", "hass-unused-entities", "a\n", 12, None])
def test_a_path_home_assistant_would_not_take_is_refused(path):
    assert checkup.path_error(path)
    with pytest.raises(ValueError):
        checkup.apply_paths(board(view("Home")), {0: path})


def test_a_fix_changes_the_path_and_nothing_else():
    config = board(view("A", "a", ["a.1"]), view("Home", None, ["b.1"]))
    kept = copy.deepcopy(config)
    fixed = checkup.apply_paths(config, {1: "home"})
    assert config == kept
    assert fixed["views"][1].pop("path") == "home"
    assert fixed == kept


def test_an_underscore_is_fine():
    assert checkup.path_error("my_view") is None


def test_a_fix_never_makes_a_shared_path():
    with pytest.raises(ValueError):
        checkup.apply_paths(board(view("A", "a"), view("B")), {1: "a"})
    with pytest.raises(ValueError):
        checkup.apply_paths(board(view("A"), view("B")), {0: "x", 1: "x"})


def test_one_of_three_shared_paths_can_be_fixed_alone():
    config = board(view("A", "x"), view("B", "x"), view("C", "x"))
    fixed = checkup.apply_paths(config, {1: "b"})
    assert [v["path"] for v in fixed["views"]] == ["x", "b", "x"]
    assert found(fixed) == [("duplicate_path", 2, "c")]


def test_a_view_nothing_is_wrong_with_cannot_be_renamed():
    for index in (0, 5):
        with pytest.raises(ValueError):
            checkup.apply_paths(board(view("A", "a"), view("B")), {index: "new"})


def test_the_stamp_covers_the_dashboard_and_the_chosen_paths():
    config = board(view("Home"))
    mine = checkup.stamp(config, {0: "home"})
    assert mine == checkup.stamp(copy.deepcopy(config), {0: "home"})
    assert mine != checkup.stamp(config, {0: "start"})
    assert mine != checkup.stamp(board(view("Home", None, ["a.1"])), {0: "home"})


def test_the_editor_is_reached_by_number():
    hint = checkup.find_hints(board(view("A", "x"), view("B", "x")))[0]
    assert checkup.edit_url("energie-2", hint) == "/energie-2/1?edit=1"
    assert checkup.edit_url("_default", hint) == "/lovelace/1?edit=1"


def test_what_is_not_recorded_and_why():
    states = [("_default", "never_saved", True), ("y", "yaml", True), ("a/b", "ok", False),
              ("fine", "ok", True), ("broken", "failed", True)]
    assert checkup.unrecorded(states) == {"y": "yaml", "a/b": "unsafe_key"}
    # Home Assistant moved the default dashboard there; `_default` stays empty.
    assert "_default" not in checkup.unrecorded([*states, ("lovelace", "ok", True)])
    assert checkup.unrecorded([("a/b", "yaml", False)]) == {"a/b": "yaml"}
    # Home Assistant cannot open it, so no edit would ever start the recording.
    assert checkup.unrecorded([("a/b", "never_saved", False)]) == {"a/b": "unsafe_key"}
    assert checkup.unrecorded([("a/b", "failed", False)]) == {}


def test_the_default_dashboard_is_not_named_while_it_was_never_saved():
    # Home Assistant builds that page itself; there is nothing anybody can do.
    never = [("_default", "never_saved", True)]
    assert checkup.unrecorded(never) == {}
    assert checkup.unrecorded([*never, ("lovelace", "ok", True)]) == {}
    assert checkup.unrecorded([("_default", "yaml", True)]) == {"_default": "yaml"}
    assert checkup.unrecorded([("mine", "never_saved", True)]) == {"mine": "never_saved"}


def test_an_ignored_notice_returns_only_for_something_new():
    def again(before, seen, hidden=()):
        return checkup.settle(before, seen, set(hidden)).raise_again

    assert again({}, {"new": 1})
    assert again({"a": 1}, {"a": 2})
    assert not again({"a": 2}, {"a": 2})
    assert not again({"a": 2}, {"a": 1})
    assert not again({"a": 2}, {"a": 0})
    assert not again({"a": 1}, {"a": 2}, hidden=["a"])
    # Shown again after being hidden: its count was kept all along.
    assert not again(checkup.settle({}, {"a": 1}, {"a"}).counts, {"a": 1})


def test_a_dashboard_that_could_not_be_read_keeps_its_count():
    standing = checkup.settle({"a": 2, "gone": 1}, {"a": None, "b": 0}, set())
    assert standing.counts == {"a": 2, "b": 0}
    assert standing.visible == {"a": 2}
    assert not standing.raise_again


# What a new path costs. The dialog warns about exactly this, so the day one
# of these goes red the warning has to change too.


def test_a_new_path_blocks_older_undos_on_every_view():
    before = board(view("A", "a", ["a.1", "a.2"]), view("B", None, ["b.1"]))
    after = checkup.apply_paths(before, {})
    after["views"][0]["cards"].pop()
    fixed = checkup.apply_paths(after, {1: "b"})
    assert plan_undo(before, after, after).blocked is None
    assert plan_undo(before, after, fixed).blocked
    assert plan_undo(after, fixed, fixed).blocked
    assert checkup.costs_undo(after, {1: "b"})


def test_on_a_single_view_older_undos_survive():
    before = board(view("Home", None, ["a.1", "a.2"]))
    after = board(view("Home", None, ["a.1"]))
    fixed = checkup.apply_paths(after, {0: "home"})
    plan = plan_undo(before, after, fixed)
    assert plan.blocked is None
    assert restore.apply_undo(fixed, plan)["views"][0]["cards"] == before["views"][0]["cards"]
    assert not checkup.costs_undo(after, {0: "home"})


def test_a_single_view_loses_older_undos_once_a_second_view_arrives():
    before = board(view("Home", None, ["a.1", "a.2"]))
    after = board(view("Home", None, ["a.1"]))
    for fix, blocked in (({}, False), ({0: "home"}, True)):
        today = checkup.apply_paths(after, fix)
        today["views"].append(view("New", "new"))
        assert bool(plan_undo(before, after, today).blocked) is blocked


def test_put_back_after_a_resolved_shared_path_offers_a_card_that_is_not_missing():
    before = board(view("A", "x", ["a.1"]), view("B", "x", ["b.1"]))
    fixed = checkup.apply_paths(before, {1: "b"})
    offered = [item for item in find_removed(before, fixed) if item.kind == "card"]
    assert [item.payload["entity"] for item in offered] == ["b.1"]
    assert fixed["views"][1]["cards"] == before["views"][1]["cards"]
    again = restore.reinsert(fixed, offered[0])
    cards = [card["entity"] for v in again["views"] for card in v["cards"]]
    assert cards.count("b.1") == 2


def test_put_back_offers_the_view_as_it_was_before_the_path():
    before = board(view("A", "a"), view("B", None, ["b.1"]))
    fixed = checkup.apply_paths(before, {1: "b"})
    offered = find_removed(before, fixed)
    assert [item.kind for item in offered] == ["view"]
    again = restore.reinsert(fixed, offered[0])
    assert sorted(v["title"] for v in again["views"]) == ["A", "B", "B"]


def test_a_change_after_the_fix_survives_a_view_moving():
    base = board(view("A", "a"), view("B", None, ["b.1"]))
    for fix, blocked in (({}, True), ({1: "b"}, False)):
        before = checkup.apply_paths(base, fix)
        after = copy.deepcopy(before)
        after["views"][1]["cards"].append({"type": "tile", "entity": "b.2"})
        today = copy.deepcopy(after)
        today["views"].insert(0, view("New", "new"))
        plan = plan_undo(before, after, today)
        assert bool(plan.blocked) is blocked
        if not blocked:
            assert restore.apply_undo(today, plan)["views"][2] == before["views"][1]


def test_a_shared_path_already_blocked_undo_before_the_fix():
    before = board(view("A", "x", ["a.1", "a.2"]), view("B", "x"))
    after = board(view("A", "x", ["a.1"]), view("B", "x"))
    assert plan_undo(before, after, after).blocked
    assert not checkup.costs_undo(after, {1: "b"})
    # Nor is there anything left to lose for a view without a path beside it.
    mixed = board(view("A", "x"), view("B", "x"), view("C"))
    assert not checkup.costs_undo(mixed, {1: "b", 2: "c"})


def test_what_costs_undo_counts_entries_the_way_the_core_does():
    before = {"views": ["odd", view("Home", None, ["a.1", "a.2"])]}
    after = {"views": ["odd", view("Home", None, ["a.1"])]}
    assert plan_undo(before, after, after).blocked is None
    assert plan_undo(before, after, checkup.apply_paths(after, {1: "home"})).blocked
    assert checkup.costs_undo(after, {1: "home"})
