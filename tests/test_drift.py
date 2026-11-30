import json

from alerts import drift


def lex(*htmls):
    kids = [{"type": "html", "html": h, "version": 1} for h in htmls]
    kids.append({"type": "paragraph", "children": []})
    return json.dumps({"root": {"type": "root", "children": kids}})


class Fake:
    def __init__(self, posts):
        self.posts = posts

    def call(self, method, path, **params):
        slug = path.split("/")[3]
        if slug not in self.posts:
            raise SystemExit(f"Ghost said 404 to GET {path}: not found")
        return {"posts": [self.posts[slug]]}


def test_html_cards_joins_cards_in_order():
    assert drift.html_cards(lex("<p>a</p>", "<p>b</p>")) == "<p>a</p>\n<p>b</p>"


def test_compare_ignores_trailing_whitespace_and_line_endings():
    ok, _ = drift.compare("s", "<p>a</p>\n<p>b</p>\n", {"lexical": lex("<p>a</p>\r\n<p>b</p>"), "status": "published"})
    assert ok


def test_compare_flags_a_hand_edit():
    ok, why = drift.compare("s", "<p>held</p>", {"lexical": lex("<p>passed</p>"), "status": "published"})
    assert not ok and "line 1" in why


def test_run_reports_missing_and_changed(tmp_path, monkeypatch):
    monkeypatch.setattr(drift, "COPIES", tmp_path)
    (tmp_path / "same.html").write_text("<p>x</p>")
    (tmp_path / "edited.html").write_text("<p>x</p>")
    (tmp_path / "gone.html").write_text("<p>x</p>")
    g = Fake({"same": {"lexical": lex("<p>x</p>"), "status": "published"},
              "edited": {"lexical": lex("<p>y</p>"), "status": "published"}})
    assert drift.run(["same"], g) == 0
    assert drift.run([], g) == 1
