from datetime import timedelta

from django.core.exceptions import ValidationError

MINIMUM_PROHIBITION_LENGTH = timedelta(weeks=21)


def validate_prohibition_range(prohibition_range):
    """Reject a range that is reversed, spans two years or lasts under 21 weeks.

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
        raise ValidationError(
            "La période d’interdiction doit durer au moins 21 semaines consécutives."
        )
