"""Setting the school's own grades on the web (D20, D34)."""

from decimal import Decimal

from django.urls import reverse

from core.models import AuditEvent, GradeBand, StaffRole
from core.services.teaching_learning import STANDARD_SHS_BANDS, grading_bands
from core.test_role_flows import RoleFlowFixture

URL = reverse("core:grading_scales")
SIMPLE = (("A", "Good", "50"), ("B", "Fair", "0"))


class GradingFixture(RoleFlowFixture):
    def setUp(self):
        super().setUp()
        self.client = self.signed_in(self.staff("admin", StaffRole.ADMIN))

    def data(self, level, rows):
        data = {
            "level": level,
            f"{level}-TOTAL_FORMS": len(rows),
            f"{level}-INITIAL_FORMS": 0,
        }
        for number, row in enumerate(rows):
            for name, value in zip(("grade", "remark", "minimum_score"), row):
                data[f"{level}-{number}-{name}"] = value
        return data

    def save(self, level, rows, client=None):
        return (client or self.client).post(URL, self.data(level, rows), follow=True)

    def offered(self):
        return [card["level"].value for card in self.client.get(URL).context["cards"]]


class SecondaryGradingTests(GradingFixture):
    def bands(self):
        return list(grading_bands(self.classes["SHS"]))

    def test_only_administrators_may_open_it(self):
        for role in StaffRole.values:
            if role in (StaffRole.HEADMASTER, StaffRole.ADMIN):
                continue
            with self.subTest(role):
                client = self.signed_in(self.staff(f"x-{role.lower()}", role))
                self.assertNotEqual(client.get(URL).status_code, 200)
                self.save("SHS", SIMPLE, client)
                self.assertEqual(self.bands(), list(STANDARD_SHS_BANDS))

    def test_starts_from_the_standard_grades(self):
        self.assertEqual(self.offered(), ["SHS"])
        page = self.client.get(URL)
        self.assertContains(page, "standard A1 to F9")
        self.assertNotContains(page, "Use the standard grades")
        for grade, _, _ in STANDARD_SHS_BANDS:
            self.assertContains(page, f'value="{grade}"')

    def test_saving_changes_the_grades_and_is_recorded(self):
        self.assertContains(self.save("SHS", SIMPLE), "grades were saved")
        self.assertEqual(
            self.bands(), [("A", "Good", Decimal("50")), ("B", "Fair", Decimal("0"))]
        )
        event = AuditEvent.objects.get(action="grading_scale")
        self.assertEqual(event.before["grades"][0]["grade"], "A1")
        self.assertEqual(event.after["grades"][0], {"grade": "A", "remark": "Good", "from": "50"})
        self.save("SHS", SIMPLE)
        self.assertEqual(AuditEvent.objects.filter(action="grading_scale").count(), 1)

    def test_two_grades_can_swap_scores_and_a_row_can_be_emptied(self):
        self.save("SHS", (("A", "", "80"), ("B", "", "50.5"), ("C", "", "0")))
        self.save("SHS", (("B", "", "80"), ("A", "", "50.5"), ("", "", ""), ("D", "", "0")))
        self.assertEqual(
            [(grade, str(score)) for grade, _, score in self.bands()],
            [("B", "80.00"), ("A", "50.50"), ("D", "0.00")],
        )

    def test_a_scale_must_make_sense(self):
        for rows, message in (
            ((("A", "", "50"),), "starts at 0"),
            ((("A", "", "50"), ("a", "", "0")), "each grade only once"),
            ((("A", "", "0"), ("B", "", "0")), "start at the same score"),
            ((("", "", ""),), "at least one grade"),
            ((("A", "", ""), ("B", "", "0")), "lowest score for this grade"),
            ((("", "Good", "50"), ("B", "", "0")), "Enter the grade"),
            ((("A", "", "101"), ("B", "", "0")), "less than or equal to 100"),
        ):
            with self.subTest(message):
                self.assertContains(self.save("SHS", rows), message)
                self.assertEqual(self.bands(), list(STANDARD_SHS_BANDS))

    def test_going_back_to_the_standard_grades(self):
        self.save("SHS", SIMPLE)
        self.client.post(URL, {"level": "SHS", "action": "reset"})
        self.assertEqual(self.bands(), list(STANDARD_SHS_BANDS))
        self.client.post(URL, {"level": "SHS", "action": "reset"})
        self.assertEqual(AuditEvent.objects.filter(action="grading_scale").count(), 2)

    def test_configuration_links_to_it(self):
        self.assertContains(
            self.client.get(reverse("core:configuration")), f'href="{URL}"'
        )


class BasicGradingTests(GradingFixture):
    levels = ("KG", "PRIMARY", "JHS")

    def test_only_the_schools_own_levels(self):
        before = GradeBand.objects.count()
        self.assertEqual(self.offered(), ["KG", "PRIMARY"])
        self.assertContains(self.client.get(URL), "official NaCCA scale")
        for level in ("SHS", "JHS", "nonsense"):
            with self.subTest(level):
                self.assertEqual(self.save(level, SIMPLE).status_code, 404)
        self.assertEqual(GradeBand.objects.count(), before)

    def test_primary_shows_scores_only_until_grades_are_set(self):
        primary = self.classes["PRIMARY"]
        self.assertFalse(grading_bands(primary))
        self.save("PRIMARY", SIMPLE)
        self.assertEqual(len(grading_bands(primary)), 2)
        self.assertFalse(grading_bands(self.classes["KG"]))
        self.client.post(URL, {"level": "PRIMARY", "action": "reset"})
        self.assertFalse(grading_bands(primary))
