from harvester import fulltext, site


def test_withheld_or_flagged_text_is_never_indexed():
    assert fulltext._skip({"trade_secret_marked": True})
    assert fulltext._skip({"withheld": "trade-secret marker in file name"})
    assert fulltext._skip({"review": "trade-secret brackets in text"})
    assert not fulltext._skip({"text_file": "data/text/1/1/1.txt"})


def test_note_lists_the_twelve_dockets_and_starts_hidden():
    note = site.text_note({})
    assert note.count("<li>") == 12
    assert 'id="textnote" hidden' in note


def test_note_says_what_is_and_is_not_searched():
    note = site.text_note({})
    assert "read in full" not in note
    assert "On other dockets, most filings are matched only by title" in note
    assert "never stored or searched" in note


def test_cap_reads_the_longest_filing_whole():
    assert fulltext.MAX_CHARS >= 7_000_000
