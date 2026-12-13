from datetime import datetime

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase
from django.utils import timezone

from core.models import RollCallSession
from core.services.roll_call import validate_roll_call_start_time


class RollCallScheduleTests(SimpleTestCase):
    def test_morning_window_includes_both_boundaries(self):
        for hour, minute in ((4, 30), (6, 30)):
            with self.subTest(hour=hour, minute=minute):
                validate_roll_call_start_time(
                    RollCallSession.SessionType.MORNING,
                    timezone.make_aware(datetime(2026, 1, 1, hour, minute)),
                )

    def test_scheduled_roll_calls_are_rejected_outside_their_windows(self):
        outside_times = (
            (RollCallSession.SessionType.MORNING, 4, 29, 59),
            (RollCallSession.SessionType.MORNING, 6, 30, 1),
            (RollCallSession.SessionType.MORNING, 6, 31, 0),
            (RollCallSession.SessionType.EVENING, 16, 59, 59),
            (RollCallSession.SessionType.EVENING, 22, 0, 1),
            (RollCallSession.SessionType.EVENING, 22, 1, 0),
        )
        for session_type, hour, minute, second in outside_times:
            with self.subTest(session_type=session_type, hour=hour, minute=minute):
                with self.assertRaises(ValidationError):
                    validate_roll_call_start_time(
                        session_type,
                        timezone.make_aware(
                            datetime(2026, 1, 1, hour, minute, second)
                        ),
                    )

    def test_evening_boundaries_are_inclusive_and_special_is_unrestricted(self):
        for hour, minute in ((17, 0), (22, 0)):
            with self.subTest(hour=hour, minute=minute):
                validate_roll_call_start_time(
                    RollCallSession.SessionType.EVENING,
                    timezone.make_aware(datetime(2026, 1, 1, hour, minute)),
                )

        validate_roll_call_start_time(
            RollCallSession.SessionType.SPECIAL,
            timezone.make_aware(datetime(2026, 1, 1, 2, 0)),
        )
