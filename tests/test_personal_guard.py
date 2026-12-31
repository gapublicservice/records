import unittest

from harvester import guard

HEADER = ("PeriodName  BatchDate  VendName  Household Award  10% Admin Fee  Total Expended  "
          "ClientHH  CaseID  CntyName  Vendor Account Number  Account Holder's Name  "
          "Client Household Income")


def roster(rows: int) -> str:
    body = [f"{i}  NOV 2026  NOV 2026  Gas Co  500  50  550  2  26-255-{1000 + i}  "
            f"Sample  {9000000000 + i}  Pat Example{i}  1" for i in range(1, rows + 1)]
    return "\n".join(["Report cover", HEADER] + body)


class PersonalListTest(unittest.TestCase):
    def test_roster_held_back(self):
        reason, review = guard.text_reason(roster(10))
        self.assertEqual(reason, guard.PERSONAL_REASON)
        self.assertIsNone(review)

    def test_few_rows_not_held(self):
        self.assertFalse(guard.personal_list(roster(3)))

    def test_case_ids_and_counties_alone_not_held(self):
        head = "CaseID  BatchDate  VendName  Amount  AdminFee  TotalExp  NumOfAps  ClientHH  CntyName"
        rows = [f"26-255-{1000 + i}  NOV 2026  Gas Co  500  50  550  1  2  Cobb  1234567" for i in range(10)]
        self.assertFalse(guard.personal_list("\n".join([head] + rows)))

    def test_ordinary_filing_not_held(self):
        text = ("Georgia Power Company respectfully submits its account of fuel costs. "
                "The Company's account number 1234567 for the fund is listed below.\n" * 20)
        self.assertFalse(guard.personal_list(text))


if __name__ == "__main__":
    unittest.main()
