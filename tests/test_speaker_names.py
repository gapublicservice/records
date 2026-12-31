import importlib.util
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location("speaker_names", Path(__file__).resolve().parent.parent / "tools" / "speaker_names.py")
sn = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sn)


def _tr(lines):
    t, segs = 0.0, []
    for who, text in lines:
        segs.append({"start": t, "end": t + 5, "text": text, "speaker": who})
        t += 6
    return {"id": "2026-12-10-committee", "segments": segs}


AGENDAS = {"events": {"x": {"date": "2026-12-10", "files": [{"text": [
    "C-1. DOCKET NO. 57458: North Georgia EMC: Consideration of Application for Financing Authority. (Alicia McBride)", "",
    "R-1. DOCKET NO. 28944: Troup Countywide Safety Plan. (Janey Chauvet, Nijah James)", ""]}]}}}


class SpeakerNames(unittest.TestCase):
    def test_commissioners_by_date(self):
        self.assertEqual(sn.commissioners_on("2025-12-01")["Johnson"], "Fitz Johnson")
        self.assertEqual(sn.commissioners_on("2026-12-10")["Johnson"], "Alicia M. Johnson")
        self.assertIn("Wise", sn.commissioners_on("2026-12-10"))
        self.assertNotIn("Pridemore", sn.commissioners_on("2026-12-10"))

    def test_agenda_presenters(self):
        got = sn.agenda_presenters(AGENDAS, "2026-12-10")
        self.assertEqual(got, {"C1": ["Alicia McBride"], "R1": ["Janey Chauvet", "Nijah James"]})

    def test_clues(self):
        named = sn.name_turns(_tr([
            ("A", "Thank you, Commissioner Hubbard. Commissioner Johnson."),
            ("B", "Good morning, Commissioners. We have nothing on the telecom agenda."),
            ("A", "Thank you. Energy, please."),
            ("B", "Good morning, Commissioners. My name is Maritza Rivera from the GUFPA Department."),
            ("A", "Any questions?"),
            ("B", "Good morning. C1, docket number 57458, North Georgia EMC."),
            ("A", "Thanks."),
            ("B", "Item R1 is docket 28944, the Troup Countywide Safety Plan."),
            ("A", "Okay. Thank you, Janie. Any others?"),
            ("C", "Good afternoon, my name is Pat Doe. I'm a long-term customer."),
        ]), "2026-12-10", AGENDAS)
        got = [(t["name"], t["confidence"]) for t in named]
        self.assertEqual(got[1], ("Alicia M. Johnson", "medium"))            # called just before
        self.assertEqual(got[3], ("Maritza Rivera", "high"))                 # said her name
        self.assertEqual(got[5], ("Alicia McBride", "low"))                  # agenda only
        self.assertEqual(got[7], ("Janey Chauvet", "high"))                  # agenda + thanked
        self.assertEqual(got[9][0], "Pat Doe")
        self.assertEqual(named[9]["role"], "member of the public")
        self.assertIn("as heard", named[9]["why"])
        self.assertEqual(got[0], (None, "unsure"))                           # never named from the letter alone

    def test_a_handoff_inside_one_letter_is_unsure(self):
        named = sn.name_turns(_tr([
            ("A", "Questions on R9?"),
            ("B", "No."),
            ("A", "All right, thank you, Miss Pryor. That it? All right, R10. Good morning. Ben Deitchman from the Electric Unit. R10 is docket 55973."),
        ]), "2026-12-10", {})
        self.assertEqual(named[2]["name"], "Ben Deitchman")
        self.assertEqual(named[2]["confidence"], "unsure")
        self.assertIn("more than one voice under this letter", named[2]["why"])

    def test_carry_stops_when_someone_new_starts(self):
        named = sn.name_turns(_tr([
            ("B", "Good morning, Commissioners. My name is Maritza Rivera from the GUFPA Department."),
            ("A", "Questions?"),
            ("B", "C2, consideration of a Rule NISI."),
            ("A", "Thank you."),
            ("B", "Good afternoon, Commissioners. I've attended these hearings for years."),
        ]), "2026-12-10", {})
        self.assertEqual(named[2]["name"], "Maritza Rivera")
        # a new greeting under the same letter may be someone else: never more than low
        self.assertEqual(named[4]["confidence"], "low")

    def test_offices_are_not_people(self):
        named = sn.name_turns(_tr([("A", "Good morning. This is Hearing Officer speaking."),
                                   ("B", "Good morning. This is Georgia Power on the line.")]), "2026-12-10", {})
        self.assertEqual([t["name"] for t in named], [None, None])

    def test_one_voice_named_across_the_meeting(self):
        named = sn.name_turns(_tr([
            ("A", "Thank you. Commissioner Johnson."),
            ("D", "Thank you, Mr. Chairman. I have a question about the loan."),
            ("A", "Go ahead."),
            ("D", "What is the interest rate?"),
            ("B", "It is fixed."),
            ("D", "Okay."),
        ]), "2026-12-10", {})
        self.assertEqual([(t["name"], t["confidence"]) for t in named if t["letter"] == "D"],
                         [("Alicia M. Johnson", "medium"), ("Alicia M. Johnson", "low"), ("Alicia M. Johnson", "low")])

    def test_voice_alone_never_reaches_far(self):
        tr = _tr([("A", "Commissioner Johnson."), ("D", "Thank you. A question."), ("A", "Yes.")])
        tr["segments"].append({"start": 2000, "end": 2005, "text": "That is false.", "speaker": "D"})
        named = sn.name_turns(tr, "2026-12-10", {})
        self.assertEqual((named[-1]["name"], named[-1]["confidence"]), (None, "unsure"))


if __name__ == "__main__":
    unittest.main()


def test_names_with_inner_capitals():
    m = sn._SELF[0].search("Well, my name is Christine McDonald, and I am a member")
    assert m and m.group(1) == "Christine McDonald"
    m = sn._SELF[0].search("My name is Pat O'Neal.")
    assert m and m.group(1) == "Pat O'Neal"


def test_public_names_only_backed_commissioners_staff_lawyers():
    def t(name, role, conf, why, text="word " * 20):
        return {"start": 0, "end": 1, "name": name, "role": role, "confidence": conf, "why": why, "text": text}
    assert sn.public_label(t("Nijah James", "Commission Staff", "high", ["self"]))["speaker"] == "Nijah James"
    assert sn.public_label(t("Peter Hubbard", "Commissioner", "medium", ["called"]))["speaker_role"] == "Commissioner"
    # a thank-you alone, a short turn, a carried name, a surname alone: not shown
    assert sn.public_label(t("Peter Hubbard", "Commissioner", "medium", ["thanked"])) is None
    assert sn.public_label(t("Peter Hubbard", "Commissioner", "medium", ["called"], "Thank you so much.")) is None
    assert sn.public_label(t("Janey Chauvet", "Commission Staff", "low", ["carried from the same letter"])) is None
    assert sn.public_label(t("Nancy Tyer", "Commission Staff", "high", ["called", "thanked", "surname only"])) is None
    # members of the public and company speakers, even when they give their own name: never
    assert sn.public_label(t("Pat Doe", "member of the public", "high", ["self", "as heard"],
                             "My name is Pat Doe and I live in Decatur.")) is None
    assert sn.public_label(t("Pat Doe", "for Atlanta Gas Light", "high", ["self", "as heard"],
                             "I am Pat Doe, Senior Vice President of Operations for Atlanta Gas Light.")) is None
    lab = sn.public_label(t("Lindsay Williamson", "for Holland", "high", ["self", "as heard"],
                            "Good morning. Lindsay Williamson with Holland and Knight on behalf of, uh, Liberty Utilities. The rest."))
    assert lab == {"speaker": "Lindsay Williamson", "speaker_role": "lawyer for Liberty Utilities"}
