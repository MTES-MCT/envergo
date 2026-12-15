from dataclasses import dataclass
from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.db.models import CheckConstraint, Q

from envergo.pages.templatetags.utils import official_day_and_month

MINIMUM_PROHIBITION_WEEKS = 21
MINIMUM_PROHIBITION_LENGTH = timedelta(weeks=MINIMUM_PROHIBITION_WEEKS)


def prohibition_range_bounds_constraint(name):
    """Database rule requiring both bounds of `prohibition_range`, or neither."""
    both_bounds = Q(prohibition_range__startswith__isnull=False) & Q(
        prohibition_range__endswith__isnull=False
    )
    no_bounds = Q(prohibition_range__startswith__isnull=True) & Q(
        prohibition_range__endswith__isnull=True
    )
    message = "Période d’interdiction : précisez à la fois une date de début et une date de fin, ou aucune date."
    return CheckConstraint(
        condition=Q(both_bounds | no_bounds),
        name=name,
        violation_error_message=message,
    )


def validate_prohibition_range(prohibition_range):
    """Reject a range that is reversed, spans two years or is too short.

    A missing range, or one missing a bound, is valid.
    """
    if prohibition_range is None:
        return

    start = prohibition_range.lower
    end = prohibition_range.upper
    if start is None or end is None:
        return

    if end <= start:
        raise ValidationError(
            "La date de fin doit être postérieure à la date de début."
        )
    if start.year != end.year:
        raise ValidationError("Merci de renseigner deux dates de la même année.")
    if end - start < MINIMUM_PROHIBITION_LENGTH:
        message = f"La période d’interdiction doit durer au moins {MINIMUM_PROHIBITION_WEEKS} semaines consécutives."
        raise ValidationError(message)


def calendar_day(any_date):
    """The (month, day) of a date, the part that recurs every year."""
    return (any_date.month, any_date.day)


@dataclass(frozen=True)
class ProhibitionPeriod:
    """A yearly period when works on hedges are forbidden.

    `end` is excluded. It is the first day works are allowed again. Only the
    day and month of both dates matter.
    """

    start: date
    end: date

    @classmethod
    def from_range(cls, prohibition_range):
        """Build a period from a stored range, or None when it has no bounds."""
        if prohibition_range is None:
            return None

        start = prohibition_range.lower
        end = prohibition_range.upper
        if start is None or end is None:
            return None

        return cls(start, end)

    @classmethod
    def covering(cls, periods):
        """The shortest period covering every given period, or None when there are none.

        Missing periods (None) are skipped.
        """
        present_periods = [period for period in periods if period is not None]
        if not present_periods:
            return None

        starts = [period.start for period in present_periods]
        earliest_start = min(starts, key=calendar_day)

        ends = [period.end for period in present_periods]
        latest_end = max(ends, key=calendar_day)

        return cls(earliest_start, latest_end)

    @property
    def display(self) -> str:
        """French text with the last prohibited day, e.g. "du 1er mars au 31 août inclus"."""
        last_day = self.end - timedelta(days=1)
        return f"du {official_day_and_month(self.start)} au {official_day_and_month(last_day)} inclus"

    def __contains__(self, tested_date: date) -> bool:
        """Whether works on hedges are forbidden on `tested_date`, in any year."""
        start_day = calendar_day(self.start)
        end_day = calendar_day(self.end)
        tested_day = calendar_day(tested_date)
        return start_day <= tested_day < end_day

    def first_allowed_work_date(self, blocked_date):
        """First day works are allowed again, or None if already allowed."""
        if blocked_date not in self:
            return None

        try:
            first_allowed = self.end.replace(year=blocked_date.year)
        except ValueError:
            # 29 February is the only day some years lack. Work then resumes on
            # 1 March, the first day that exists past the boundary.
            first_allowed = date(blocked_date.year, 3, 1)

        return first_allowed
