"""Single definition of an active student and active boarder.

The audit found the house overview and housing report using different
populations (F-14).  All current-occupancy views, capacity checks, roll-call
rosters, and operational counts must use these helpers.  Historical views can
still query ``Student`` directly.
"""

from core.models import Student

ACTIVE_ENROLLMENT_STATUSES = (
    Student.EnrollmentStatus.ENROLLED,
    Student.EnrollmentStatus.APPROVED,
    Student.EnrollmentStatus.IN_PROGRESS,
)


def format_bed_label(bed_number, room_capacity=None, include_slot=False):
    """
    Format a 1-based bed slot number into a clear double-bed (bunk) designation.

    In Senior High School boarding houses, dormitories predominantly use double-decker
    (bunk) beds. Odd slot numbers represent Upper bunks, and even numbers represent Lower bunks.

    Examples:
        - Slot 1 -> "Bed 1 · Upper" (or "Bed 1 · Upper (Slot 1)" when include_slot=True)
        - Slot 2 -> "Bed 1 · Lower"
        - Slot 3 -> "Bed 2 · Upper"
        - Slot 4 -> "Bed 2 · Lower"
    If capacity is odd and bed_number is the final slot:
        - Slot 5 (of 5) -> "Bed 3 · Single"
    """
    if bed_number is None:
        return ""
    try:
        num = int(bed_number)
    except (TypeError, ValueError):
        return f"Bed {bed_number}"

    if num <= 0:
        return f"Bed {num}"

    bunk_number = (num + 1) // 2
    if room_capacity and room_capacity % 2 != 0 and num == room_capacity:
        label = f"Bed {bunk_number} · Single"
    else:
        position = "Upper" if num % 2 != 0 else "Lower"
        label = f"Bed {bunk_number} · {position}"

    if include_slot:
        return f"{label} (Slot {num})"
    return label


def active_students():
    """Students who have not completed/left the school."""
    return Student.objects.filter(status__in=ACTIVE_ENROLLMENT_STATUSES)


def active_boarders():
    """Current boarding population, including approved/in-progress admissions."""
    return active_students().filter(residency=Student.ResidencyStatus.BOARDING)


def active_boarders_for_dormitory(dormitory):
    return active_boarders().filter(dormitory=dormitory)


def active_boarders_for_house(house):
    return active_boarders().filter(house=house)
