"""Paged tables must receive their real row count and page every row."""
from __future__ import annotations

import re

from django.urls import reverse
from django.utils import timezone

from core.api.tests.factories import create_staff
from core.models import (
    AssessmentReminder,
    DisputeCase,
    LateReturnIncident,
    SickBayVisit,
    StaffRole,
    TimeTable,
    TimetableGenerationReport,
)
from core.test_campus_access_control import CampusAcademicsBaseTestCase


class TablePaginationTests(CampusAcademicsBaseTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def _assert_table(self, name, rows, page_size=15, start="", **params):
        response = self.client.get(reverse(f"core:{name}"), params)
        self.assertEqual(response.status_code, 200)
        section = response.content.decode().split(start, 1)[-1] if start else (
            response.content.decode()
        )
        table = section[section.index("tablePagination(") :]
        self.assertTrue(table.startswith(f"tablePagination({rows}, {page_size})"), table[:40])
        table = table[: table.index('aria-label="Table pagination"')]
        self.assertEqual(
            re.findall(r'x-show="rowIsVisible\((\d+)\)"', table),
            [str(index) for index in range(rows)],
        )

    def test_disputes(self):
        for number in range(2):
            DisputeCase.objects.create(
                student=self.student_a,
                category=DisputeCase.Category.OTHER,
                details=f"Dispute {number}",
                raised_by=self.admin,
            )
        self._assert_table("dispute_cases", 2)

    def test_late_returns(self):
        LateReturnIncident.objects.all().delete()
        for exeat in (self.exeat_a, self.exeat_b):
            LateReturnIncident.objects.create(
                exeat=exeat,
                student=exeat.student,
                expected_return=timezone.now(),
                owner=self.senior_a.housemaster,
            )
        self._assert_table("late_return_incidents", 2)

    def test_both_sick_bay_tables(self):
        SickBayVisit.objects.create(
            student=self.student_a,
            checked_in_by=self.admin,
            checked_out_by=self.admin,
            checked_out_at=timezone.now(),
        )
        self.client.force_login(create_staff("nurse", role=StaffRole.MEDICAL))
        self._assert_table("sick_bay_visits", 2)
        self._assert_table("sick_bay_visits", 1, start='aria-label="Table pagination"')

    def test_hod_reminders(self):
        for number in range(3):
            AssessmentReminder.objects.create(
                academic_year=self.year,
                teacher=self.teacher_a.profile,
                subject=self.subject,
                class_group=self.class_a,
                title=f"SBA {number}",
                due_date=timezone.localdate(),
            )
        self._assert_table(
            "hod_dashboard",
            3,
            page_size=12,
            start="Department Assessment Reminders",
        )

    def test_solver_repairs(self):
        TimetableGenerationReport.objects.create(
            timetable=TimeTable.objects.create(academic_year=self.year),
            academic_year=self.year,
            summary_json={
                "resolution_log": [
                    {"action": "advisory_preference_override", "block": "A", "reason": "R"}
                ]
                * 3
            },
        )
        self._assert_table("timetable_dashboard", 3)
