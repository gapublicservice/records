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
