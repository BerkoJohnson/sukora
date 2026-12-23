"""Services for staff account administration and password lifecycle management."""
import logging
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from core.models import (
    AcademicYear,
    ClassGroup,
    ConfigurationAuditLog,
    Department,
    FormMasterAssignment,
    HouseMaster,
    SchoolConfiguration,
    StaffRole,
)
from core.permissions import NON_TEACHING_ROLES

logger = logging.getLogger(__name__)


def _evict_user_auth_caches(user) -> None:
    """Clear in-memory OneToOne profile/housemaster caches after role/house mutations."""
    if user is None:
        return
    if hasattr(user, "_cached_user_profile"):
        delattr(user, "_cached_user_profile")
    state_cache = getattr(getattr(user, "_state", None), "fields_cache", None)
    if isinstance(state_cache, dict):
        state_cache.pop("profile", None)
        state_cache.pop("housemaster", None)


def sync_staff_account_lifecycle(
    user,
    profile,
    *,
    role: str,
    is_teacher: bool = False,
    phone_number: str = "",
    department=None,
    department_provided: bool = False,
    campus=None,
    campus_provided: bool = False,
    house=None,
    house_provided: bool = False,
    dormitories=None,
    dormitories_provided: bool = False,
    headed_departments=None,
    form_master_classes=None,
    duties_submitted: bool = False,
    actor=None,
) -> None:
    """
    Synchronize `UserProfile`, `HouseMaster`, `Department.head`, `FormMasterAssignment`,
    and `ClassGroup.form_master` across Web Configuration Hub, Roll-Call Staff, and `/api/v1/`.

    Guarantees:
    - Promoting/reassigning `HOUSEMASTER` -> `SENIOR_HOUSEMASTER` with `house=None`
      updates `HouseMaster(is_senior_housemaster=True, house=None)` so `get_user_profile()`
      never reverts `profile.role` back to `HOUSEMASTER`.
    - Reassigning away from house roles deletes stale `HouseMaster` rows and evicts
      cached `user.housemaster` relations.
    - Reassigning away from `HOD` or `FORM_MASTER` / teaching roles cleans up stale
      `Department.head`, `FormMasterAssignment`, and `ClassGroup.form_master` pointers.
    """
    is_teacher_flag = (
        True
        if role == StaffRole.TEACHER
        else False
        if role in NON_TEACHING_ROLES
        else bool(is_teacher)
    )
    profile.role = role
    profile.is_teacher = is_teacher_flag

    update_fields = ["role", "is_teacher", "updated_at"]
    if phone_number is not None:
        profile.phone_number = phone_number
        update_fields.append("phone_number")

    if department_provided or not (is_teacher_flag or role == StaffRole.HOD):
        profile.department = (
            department if (is_teacher_flag or role == StaffRole.HOD) else None
        )
        update_fields.append("department")
    if campus_provided:
        profile.campus = campus
        update_fields.append("campus")

    profile.save(update_fields=update_fields)

    dormitory_list = list(dormitories or [])
    if dormitories_provided:
        profile.roll_call_dormitories.set(dormitory_list)
    elif role not in {
        StaffRole.SENIOR_HOUSEMASTER,
        StaffRole.HOUSEMASTER,
        StaffRole.HOUSE_TUTOR,
    }:
        profile.roll_call_dormitories.clear()
        dormitory_list = []
    else:
        dormitory_list = list(profile.roll_call_dormitories.select_related("house").all())

    resolved_house = house
    if not resolved_house and dormitory_list:
        resolved_house = dormitory_list[0].house

    active_house_role = (
        role
        if role
        in {
            StaffRole.SENIOR_HOUSEMASTER,
            StaffRole.HOUSEMASTER,
            StaffRole.HOUSE_TUTOR,
        }
        else None
    )

    if active_house_role is not None:
        hm = HouseMaster.objects.filter(user=user).first()
        if not hm:
            hm_with_staff_id = HouseMaster.objects.filter(staff_id=user.username).first()
            if hm_with_staff_id and (
                hm_with_staff_id.user is None or hm_with_staff_id.user == user
            ):
                hm = hm_with_staff_id
                hm.user = user

        target_is_senior = active_house_role == StaffRole.SENIOR_HOUSEMASTER
        if resolved_house is None and hm is not None and not house_provided and not target_is_senior:
            resolved_house = hm.house

        if target_is_senior or resolved_house is not None:
            full_name = f"{user.first_name} {user.last_name}".strip() or user.username
            effective_phone = profile.phone_number or "+233000000000"
            if hm:
                if house_provided or resolved_house is not None or target_is_senior:
                    hm.house = resolved_house
                hm.full_name = full_name
                hm.phone_number = effective_phone
                hm.is_senior_housemaster = target_is_senior
                if dormitory_list:
                    hm.assigned_dormitory = dormitory_list[0]
                elif dormitories_provided or hm.house is None or (
                    hm.assigned_dormitory_id
                    and hm.assigned_dormitory.house_id != hm.house_id
                ):
                    hm.assigned_dormitory = None
                hm.save()
            else:
                staff_id_val = user.username
                if HouseMaster.objects.filter(staff_id=staff_id_val).exists():
                    staff_id_val = f"{user.username}-{user.pk}"
                HouseMaster.objects.create(
                    user=user,
                    house=resolved_house,
                    full_name=full_name,
                    staff_id=staff_id_val,
                    phone_number=effective_phone,
                    is_senior_housemaster=target_is_senior,
                    assigned_dormitory=dormitory_list[0] if dormitory_list else None,
                )
    else:
        HouseMaster.objects.filter(user=user).delete()

    # Sync Headed Departments (HOD)
    if role == StaffRole.HOD and (headed_departments is not None or duties_submitted):
        headed_depts = list(headed_departments or [])
        if (
            not headed_depts
            and profile.department_id
            and profile.department.head_id in (None, profile.pk)
        ):
            headed_depts = [profile.department]
        for dept in headed_depts:
            if dept.head_id != profile.pk:
                dept.head = profile
                dept.save(update_fields=["head", "updated_at"])
        if duties_submitted:
            Department.objects.filter(head=profile).exclude(
                pk__in=[d.pk for d in headed_depts]
            ).update(head=None)
    elif role in NON_TEACHING_ROLES or (role != StaffRole.HOD and duties_submitted):
        Department.objects.filter(head=profile).update(head=None)

    # Sync Form Master Assignments & live ClassGroup.form_master
    from core.services.teaching_learning import (
        configure_form_master_assignment_for_staff,
    )

    active_year = (
        AcademicYear.objects.filter(is_current=True).first()
        or AcademicYear.objects.order_by("-start_date").first()
    )
    if role == StaffRole.FORM_MASTER and (
        form_master_classes is not None or duties_submitted
    ):
        selected_cgs = list(form_master_classes or [])
        for cg in selected_cgs:
            if active_year:
                configure_form_master_assignment_for_staff(
                    academic_year=active_year,
                    class_group=cg,
                    teacher=profile,
                    actor=actor,
                )
            elif cg.form_master_id != profile.pk:
                cg.form_master = profile
                cg.save(update_fields=["form_master", "updated_at"])
        if duties_submitted:
            if active_year:
                FormMasterAssignment.objects.filter(
                    academic_year=active_year,
                    teacher=profile,
                    is_active=True,
                ).exclude(class_group_id__in=[c.pk for c in selected_cgs]).update(
                    is_active=False
                )
            ClassGroup.objects.filter(form_master=profile).exclude(
                pk__in=[c.pk for c in selected_cgs]
            ).update(form_master=None)
    elif role in NON_TEACHING_ROLES or (
        role != StaffRole.FORM_MASTER and not is_teacher_flag
    ):
        FormMasterAssignment.objects.filter(
            teacher=profile,
            is_active=True,
        ).update(is_active=False)
        ClassGroup.objects.filter(form_master=profile).update(form_master=None)

    _evict_user_auth_caches(user)


def generate_staff_password_reset_url(request, user) -> str:
    """Generate a secure, single-use, time-limited password reset link."""
    uidb64 = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    reset_path = reverse("core:password_reset_confirm", kwargs={"uidb64": uidb64, "token": token})
    return request.build_absolute_uri(reset_path)


def send_staff_password_reset_email(request, user, actor=None) -> str:
    """
    Send a secure password reset link to a staff member's email address.

    Args:
        request: The current HttpRequest (used to construct absolute URLs).
        user: The User instance requesting or receiving the reset.
        actor: The User instance performing the admin action (defaults to request.user).

    Returns:
        The generated reset URL.

    Raises:
        ValueError: If user has no valid email address.
    """
    if not user.email:
        raise ValueError(f"Staff member {user.username} does not have an email address configured.")

    reset_url = generate_staff_password_reset_url(request, user)
    school_config = SchoolConfiguration.get_solo()
    school_name = (school_config.name if school_config else "") or "Eden High School"

    timeout_seconds = getattr(settings, "PASSWORD_RESET_TIMEOUT", 86400)
    expiry_hours = max(1, timeout_seconds // 3600)

    context = {
        "user": user,
        "reset_url": reset_url,
        "school_name": school_name,
        "expiry_hours": expiry_hours,
        "actor": actor or getattr(request, "user", None),
    }

    subject = f"[{school_name}] Password Reset Link for Your Staff Account"
    text_content = render_to_string("emails/staff_password_reset.txt", context)
    html_content = render_to_string("emails/staff_password_reset.html", context)

    sender = getattr(settings, "DEFAULT_FROM_EMAIL", "no-reply@localhost") or "no-reply@localhost"

    message = EmailMultiAlternatives(
        subject=subject,
        body=text_content,
        from_email=sender,
        to=[user.email],
    )
    message.attach_alternative(html_content, "text/html")
    message.send(fail_silently=False)

    actor_user = actor if (actor and actor.is_authenticated) else (
        request.user if (hasattr(request, "user") and request.user.is_authenticated) else None
    )

    ConfigurationAuditLog.objects.create(
        actor=actor_user,
        event=ConfigurationAuditLog.Event.STAFF_ROLE_CHANGED,
        description=f"Password reset link emailed to {user.get_full_name() or user.username} ({user.email}).",
        details={
            "user_id": str(user.pk),
            "email": user.email,
            "action": "password_reset_sent",
            "expiry_hours": expiry_hours,
        },
    )

    logger.info("Password reset email sent to staff member pk=%s email=%s", user.pk, user.email)
    return reset_url
