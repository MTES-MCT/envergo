import re
from datetime import timedelta
from textwrap import dedent

from dateutil.relativedelta import relativedelta
from django import forms
from django.core.exceptions import ValidationError
from django.forms.fields import FileField
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.functional import cached_property
from django.utils.safestring import mark_safe

from envergo.moulinette.forms import DisplayChoiceField
from envergo.moulinette.utils import MoulinetteUrl
from envergo.petitions.models import (
    DECISIONS,
    FORBIDDEN_STAGE_TRANSITIONS,
    STAGES,
    PetitionProject,
    Simulation,
    StatusLog,
)
from envergo.petitions.services import keep_line_breaks_on_demarche_numerique
from envergo.petitions.templatetags.petitions import format_ds_number
from envergo.urlmappings.utils import resolve_consultation_url
from envergo.utils.fields import EnrichedChoices, ProjectStageField
from envergo.utils.forms import AllowedFileTypesMixin
from envergo.utils.urls import remove_from_qs
from envergo.utils.validators import ZIP_MIME_TYPES


class PetitionProjectForm(forms.ModelForm):
    """Form for creating a petition project."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["moulinette_url"].required = True
        self.fields["_category"].required = True

    def clean_moulinette_url(self):
        """Remove the date parameter from the moulinette url if there is one

        We keep the date during simulations because it can be used for project alternatives or for simulations at a
        given point in time. However, when creating a file, we want to take current legislation into account, so we
        remove the date if necessary.
        """
        moulinette_url = self.cleaned_data["moulinette_url"]
        cleaned_moulinette_url = remove_from_qs(moulinette_url, "date")
        return cleaned_moulinette_url

    class Meta:
        model = PetitionProject
        fields = [
            "moulinette_url",
            "_category",
        ]


class PetitionProjectInstructorNotesForm(forms.ModelForm):
    """Form for adding instructor fields to a petition project."""

    class Meta:
        model = PetitionProject
        fields = [
            "instructor_free_mention",
            "instructor_private_mention",
        ]
        widgets = {
            "instructor_free_mention": forms.Textarea(
                attrs={
                    "rows": 15,
                    "placeholder": "Ajoutez vos notes ici…",
                },
            ),
            "instructor_private_mention": forms.Textarea(
                attrs={
                    "rows": 15,
                    "placeholder": "Ajoutez vos notes privées ici…",
                },
            ),
        }
        labels = {
            "instructor_free_mention": "Notes pour tous les services consultés",
            "instructor_private_mention": "Notes internes au service coordonnateur",
        }
        help_texts = {
            "instructor_free_mention": (
                "Partagez ici tout ce qui est utile à la collaboration"
                " entre services instructeurs."
            ),
            "instructor_private_mention": (
                "Partagez ici tout ce qui est utile à votre suivi de la demande."
                " Les services consultés n'ont pas accès à ces notes."
            ),
        }


def validate_file_size(value):
    size_limit = 20 * 1024 * 1024  # 20 mb
    if value.size > size_limit:
        raise ValidationError(
            "Le message n'a pas pu être envoyé car la pièce jointe dépasse la taille maximale autorisée de 20 Mo."
        )


PETITION_PROJECT_ALLOWED_FILE_TYPES = {
    ".png": {"image/png"},
    ".jpg": {"image/jpeg"},
    ".jpeg": {"image/jpeg"},
    ".webp": {"image/webp"},
    ".pdf": {"application/pdf"},
    ".zip": ZIP_MIME_TYPES,
}


class PetitionProjectInstructorMessageForm(AllowedFileTypesMixin, forms.Form):
    allowed_file_types = {"additional_file": PETITION_PROJECT_ALLOWED_FILE_TYPES}

    """Form to send a message through Démarche numérique API."""

    message_body = forms.CharField(
        label="Message",
        help_text="",
        widget=forms.Textarea(
            attrs={"rows": 8, "placeholder": "Écrivez votre message ici…"}
        ),
    )

    additional_file = FileField(
        label="Pièce jointe",
        required=False,
        help_text="""Une seule pièce jointe est autorisée par message.<br>
            Formats autorisés : images (png, jpg), pdf, zip.<br>
            Taille maximale autorisée : 20 Mo.
        """,
        validators=[validate_file_size],
    )

    class Meta:
        fields = ["message_body", "additional_file"]


# Closing requirements matrix: for each final decision, the set of closing
# fields the instructor must provide. See StateChangeForm docstring for the
# rationale behind each requirement. Decisions absent from this mapping
# (i.e. "unset") cannot close a dossier.
CLOSING_FIELD_REQUIREMENTS = {
    DECISIONS.tacit_agreement: {"simulation_check", "applicant_message"},
    DECISIONS.express_agreement: {
        "simulation_check",
        "prefectural_order",
        "applicant_message",
    },
    DECISIONS.opposition: {
        "simulation_check",
        "prefectural_order",
        "applicant_message",
    },
    DECISIONS.dropped: {"applicant_message"},
}

# Error (code, message) raised when a required closing field is missing.
CLOSING_FIELD_ERRORS = {
    "simulation_check": (
        "simulation_not_checked",
        "Pour garantir la qualité des données transmises à l'observatoire de la haie, "
        "la cohérence entre le dossier et le document de décision doit être vérifiée.",
    ),
    "prefectural_order": (
        "missing_prefectural_order",
        "Pour clore le dossier avec cette décision, un document de décision "
        "doit être joint au dossier.",
    ),
    "applicant_message": (
        "missing_applicant_message",
        "Pour clore le dossier, un message doit être envoyé au demandeur.",
    ),
}

# The switch message line that the instructor must replace with the reason.
AUTHORIZATION_REASON_PLACEHOLDER = "[À COMPLÉTER : motif de la bascule en autorisation]"

# The switch message line that the form swaps for the deadline sentence.
REFUSAL_DEADLINE_PLACEHOLDER = (
    "[DATE LIMITE – NE PAS MODIFIER NI SUPPRIMER CETTE LIGNE : "
    "elle sera remplacée par la date saisie ci-dessus]"
)
REFUSAL_DEADLINE_SENTENCE = (
    "Compte-tenu des avis qui doivent être recueillis, "
    "cette décision interviendra au plus tard le {deadline}."
)
# The placeholder alone on its line
REFUSAL_DEADLINE_PLACEHOLDER_LINE = re.compile(
    r"^[ \t\r]*" + re.escape(REFUSAL_DEADLINE_PLACEHOLDER) + r"[ \t\r]*$",
    re.MULTILINE,
)


def build_authorization_switch_message(message, refusal_deadline):
    """The message the applicant receives, from the text the instructor validated."""
    deadline = date_format(refusal_deadline, "DATE_FORMAT")
    sentence = REFUSAL_DEADLINE_SENTENCE.format(deadline=deadline)
    message_with_deadline = REFUSAL_DEADLINE_PLACEHOLDER_LINE.sub(sentence, message)
    formatted_message = keep_line_breaks_on_demarche_numerique(message_with_deadline)

    appeal_notice = render_to_string(
        "haie/petitions/authorization_switch_appeal_notice.txt"
    ).strip()
    return f"{formatted_message}\n\n{appeal_notice}"


class SimulationCheckWidget(forms.CheckboxInput):
    """Checkbox rendered inside a richer "verify the simulation" block."""

    field_template_name = "haie/petitions/forms/fields/simulation_check.html"


class StateChangeForm(AllowedFileTypesMixin, forms.ModelForm):
    """Form for updating petition project's stage.

    When the dossier is being closed (stage = "closed"), three additional
    fields become relevant, depending on the decision:
    - simulation_check: mandatory except for "dropped" (not persisted, it is
      only a procedural confirmation by the instructor);
    - prefectural_order: mandatory for "express_agreement" and "opposition";
    - applicant_message: mandatory for every decision, sent to the applicant
      through the Démarches Simplifiées messagerie.

    When an RU dossier switches to authorization, the refusal deadline is the
    date after which silence means refusal. It is mandatory, at least two
    months away, and becomes the stage due date. The applicant message is
    mandatory and must be fully completed. Its deadline placeholder line must
    be intact. The form swaps it for the deadline sentence and appends the
    appeal notice.
    """

    allowed_file_types = {"prefectural_order": PETITION_PROJECT_ALLOWED_FILE_TYPES}

    simulation_check = forms.BooleanField(
        label="J'ai vérifié que la simulation active correspond bien "
        "à la version définitive.",
        required=False,
        widget=SimulationCheckWidget(),
    )
    prefectural_order = forms.FileField(
        label="Document de décision",
        required=False,
        help_text="""Exemple : arrêté préfectoral, courrier, etc.<br />
            Pour consigner plusieurs documents, utiliser une archive au format zip.<br />
            Formats autorisés : images (png, jpg), pdf, zip.<br>
            Taille maximale autorisée : 20 Mo.
        """,
        validators=[validate_file_size],
    )
    applicant_message = forms.CharField(
        label="Message au demandeur",
        required=False,
        help_text="""
        Précisez les motifs de la décision et les éléments du dossier sur lesquels elle s'appuie.<br />
        Ce message sera transmis au demandeur avec le document de décision en pièce jointe.
        """,
        widget=forms.Textarea(attrs={"rows": 8}),
    )

    field_order = [
        "stage",
        "due_date",
        "refusal_deadline",
        "decision",
        "status_date",
        "update_comment",
        "simulation_check",
        "prefectural_order",
        "applicant_message",
    ]

    class Meta:
        model = StatusLog
        fields = [
            "stage",
            "due_date",
            "refusal_deadline",
            "decision",
            "status_date",
            "update_comment",
            "prefectural_order",
            "applicant_message",
        ]
        help_texts = {
            "update_comment": "Ce commentaire ne sera visible que par les services instructeurs dans l'historique du dossier.",  # noqa: E501
        }
        labels = {
            "due_date": "Échéance de l'étape",
        }
        widgets = {
            "stage": ProjectStageField(),
            "update_comment": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(
        self,
        *args,
        single_procedure=False,
        is_paused=False,
        can_switch_to_authorization=False,
        is_regime_unique=False,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.is_paused = is_paused
        self.can_switch_to_authorization = can_switch_to_authorization
        self.fields["due_date"].widget.attrs["placeholder"] = "JJ/MM/AAAA"
        self.fields["refusal_deadline"].widget.attrs["placeholder"] = "JJ/MM/AAAA"
        self.fields["status_date"].widget.attrs["placeholder"] = "JJ/MM/AAAA"

        # Single-procedure departments skip the "to_be_processed" stage entirely,
        # so it shouldn't even be selectable.
        if single_procedure:
            self.fields["stage"].choices = [
                (value, label)
                for value, label in self.fields["stage"].choices
                if value != "to_be_processed"
            ]

        # Under the régime unique, the tacit agreement is acquired at the end of the
        # déclaration delay, never decided by an instructor. A dossier it already
        # closed keeps the choice, so the form never swaps its decision unasked.
        closed_by_tacit_agreement = (
            self.initial.get("decision") == DECISIONS.tacit_agreement
        )
        if is_regime_unique and not closed_by_tacit_agreement:
            self.fields["decision"].choices = [
                (value, label)
                for value, label in self.fields["decision"].choices
                if value != DECISIONS.tacit_agreement
            ]

        # Pass field errors to the widget after validation
        for name, field in self.fields.items():
            bound_field = self[name]
            if bound_field.errors:
                field.widget.errors = bound_field.errors

    def clean(self):
        cleaned_data = super().clean()

        if self.is_paused:
            raise ValidationError(
                "Impossible de modifier l'état du dossier tant qu'il est "
                "en attente de compléments.",
                code="modification_while_paused",
            )
        stage = cleaned_data.get("stage")
        decision = cleaned_data.get("decision")

        if stage == "closed" and decision == "unset":
            self.add_error(
                "decision",
                ValidationError(
                    "Pour clore le dossier, le champ « Décision » doit être renseigné avec une valeur "
                    "définitive (autre que « À déterminer »).",
                    code="closed_without_decision",
                ),
            )

        previous_stage = self.initial["stage"]

        if stage == "to_be_processed" and previous_stage != "to_be_processed":
            self.add_error(
                "stage",
                ValidationError(
                    "L'étape « À instruire » n’est plus disponible car l’instruction a déjà débuté. Utiliser "
                    "plutôt la demande de compléments et la messagerie pour demander des ajustements au demandeur.",
                    code="forbidden_transition",
                ),
            )
        transition = (previous_stage, stage)
        if transition in FORBIDDEN_STAGE_TRANSITIONS:
            self.add_error(
                "stage",
                ValidationError(
                    FORBIDDEN_STAGE_TRANSITIONS[transition],
                    code="forbidden_transition",
                ),
            )

        if self.is_closing:
            self.clean_closing_fields(cleaned_data)
        elif self.is_authorization_switch:
            self.clean_authorization_switch_fields(cleaned_data)
        else:
            # The closing fields are not displayed for other stages, ignore
            # any stray submitted value.
            cleaned_data["simulation_check"] = False
            cleaned_data["prefectural_order"] = None
            cleaned_data["applicant_message"] = ""
            cleaned_data["refusal_deadline"] = None

        return cleaned_data

    @property
    def is_closing(self):
        """Whether the dossier gets closed.

        Only meaningful once the form is cleaned.
        """
        return self.cleaned_data.get("stage") == STAGES.closed

    @property
    def is_authorization_switch(self):
        """Whether the dossier enters authorization instruction from its declaration phase.

        Only meaningful once the form is cleaned.
        """
        stage = self.cleaned_data.get("stage")
        return stage == "instruction_a" and self.can_switch_to_authorization

    def clean_authorization_switch_fields(self, cleaned_data):
        """Enforce the deadline and the message the applicant is notified of."""
        # The switch hides the other closing fields. Drop any stray value.
        cleaned_data["simulation_check"] = False
        cleaned_data["prefectural_order"] = None

        refusal_deadline = cleaned_data.get("refusal_deadline")
        if refusal_deadline is None and not self.has_error("refusal_deadline"):
            self.add_error(
                "refusal_deadline",
                ValidationError(
                    "Pour basculer le dossier en autorisation, la date limite avant refus doit être renseignée.",
                    code="missing_refusal_deadline",
                ),
            )
        elif (
            refusal_deadline is not None and refusal_deadline < two_months_from_today()
        ):
            self.add_error(
                "refusal_deadline",
                ValidationError(
                    "Le délai indicatif d'instruction ne peut pas être inférieur à 2 mois.",
                    code="refusal_deadline_too_soon",
                ),
            )

        # The refusal deadline overrides the stage due date, so its errors no longer apply.
        self._errors.pop("due_date", None)
        cleaned_data["due_date"] = refusal_deadline

        message = cleaned_data.get("applicant_message", "")
        if not message:
            self.add_error(
                "applicant_message",
                ValidationError(
                    "Pour basculer le dossier en autorisation, un message doit être envoyé au demandeur.",
                    code="missing_applicant_message",
                ),
            )
        elif AUTHORIZATION_REASON_PLACEHOLDER in message:
            self.add_error(
                "applicant_message",
                ValidationError(
                    "Complétez le motif de la bascule en autorisation",
                    code="incomplete_applicant_message",
                ),
            )
        elif len(REFUSAL_DEADLINE_PLACEHOLDER_LINE.findall(message)) != 1:
            self.add_error(
                "applicant_message",
                ValidationError(
                    "Le message doit contenir une seule fois la ligne suivante, recopiée telle quelle "
                    f"sur une ligne seule : {REFUSAL_DEADLINE_PLACEHOLDER}",
                    code="altered_refusal_deadline_placeholder",
                ),
            )
        elif not self.has_error("refusal_deadline"):
            cleaned_data["applicant_message"] = build_authorization_switch_message(
                message, refusal_deadline
            )

    def reset_hidden_closing_fields(self, cleaned_data):
        """Force the fields hidden by the closing UI to their closing value.

        Closing is always effective immediately, without internal comment, next
        due date or refusal deadline. Errors on those fields are popped from
        `self._errors` directly, as the Form API offers no way to clear a
        single field error once its value is overridden server-side.
        """
        for field in ("update_comment", "due_date", "refusal_deadline", "status_date"):
            self._errors.pop(field, None)
        cleaned_data["update_comment"] = ""
        cleaned_data["due_date"] = None
        cleaned_data["refusal_deadline"] = None
        cleaned_data["status_date"] = timezone.localdate()

    def clean_closing_fields(self, cleaned_data):
        """Enforce the closing requirements, depending on the decision.

        See the class docstring and CLOSING_FIELD_REQUIREMENTS for the
        requirements matrix.
        """
        self.reset_hidden_closing_fields(cleaned_data)

        decision = cleaned_data.get("decision")
        required_fields = CLOSING_FIELD_REQUIREMENTS.get(decision)
        if required_fields is None:
            # Closing without a final decision: the parent clean() already
            # reports the error, the closing fields are not enforced.
            return

        for field, (code, message) in CLOSING_FIELD_ERRORS.items():
            if field in required_fields and not cleaned_data.get(field):
                self.add_error(field, ValidationError(message, code=code))

        if "prefectural_order" not in required_fields:
            cleaned_data["prefectural_order"] = None


def three_months_from_now():
    now = timezone.now()

    # Very naive strategy for "three months from now", but it is just for the
    # default field value, so there is no need to be super clever here.
    delta = timedelta(days=3 * 30 + 1)
    res = now + delta
    return res


def request_for_info_message(petition_project, is_regime_unique):
    """Format the default text for request for information message."""
    date = three_months_from_now()
    date_fmt = date_format(date, "d F Y")

    if is_regime_unique:
        ru_fragment = """
        Si vous ne fournissez pas les compléments demandés dans le délai imparti,
        le projet sera considéré comme abandonné. Vous devrez déposer une nouvelle
        demande pour avoir le droit de le réaliser.
        """
    else:
        ru_fragment = ""

    message = dedent(
        f"""
        Bonjour,

        Il apparaît que des informations sont manquantes pour instruire votre demande.

        Vous avez jusqu'au {date_fmt} pour les fournir via la messagerie.

        ***Liste des compléments à fournir :***

        - Pièce manquante n°1
        - Pièce manquante n°2
        - …
        {ru_fragment}
        Cordialement,
        Le guichet unique de la haie – {petition_project.department}
    """
    )
    return message.strip()


class RequestAdditionalInfoForm(forms.Form):
    """Let an instructor pause the instruction and request for more information.

    During an RU declaration, the due date is at most three months away.
    During an RU authorization, it is at most the refusal deadline.
    Otherwise, any future date is accepted.
    """

    info_due_date = forms.DateField(
        label="Date limite de réponse du demandeur",
        required=True,
        initial=three_months_from_now,
        error_messages={
            "required": "Ce champ est obligatoire. La date doit être au format JJ/MM/AAAA",
            "invalid": "La date doit être au format JJ/MM/AAAA",
        },
    )
    request_message = forms.CharField(
        label="Message au demandeur",
        required=True,
        widget=forms.Textarea(attrs={"rows": 12}),
        help_text="Complétez le message afin de lister les pièces complémentaires attendues.",
    )

    def __init__(self, *args, petition_project, **kwargs):
        super().__init__(*args, **kwargs)
        self.petition_project = petition_project

        self.fields["info_due_date"].widget.attrs["placeholder"] = "JJ/MM/AAAA"
        self.fields["info_due_date"].help_text = self.info_due_date_hint()
        self.fields["request_message"].initial = request_for_info_message(
            petition_project, petition_project.is_regime_unique()
        )

    @cached_property
    def applicable_refusal_deadline(self):
        """The refusal deadline capping the due date, or None when it does not apply."""
        if self.petition_project.is_authorization_instruction():
            return self.petition_project.silence_deadline
        return None

    def refusal_deadline_display(self):
        """The applicable refusal deadline, formatted for display."""
        return date_format(self.applicable_refusal_deadline, "DATE_FORMAT")

    def info_due_date_hint(self):
        """The help text naming the latest allowed due date, empty when there is none."""
        hint = ""
        if self.petition_project.is_declaration_instruction():
            hint = "Délai maximum : 3 mois"
        elif self.applicable_refusal_deadline:
            deadline = self.refusal_deadline_display()
            hint = f"Délai maximum : la date limite avant refus tacite ({deadline})"
        return hint

    def clean_info_due_date(self):
        info_due_date = self.cleaned_data["info_due_date"]
        today = timezone.now().date()

        if info_due_date < today:
            raise ValidationError(
                "La date limite ne peut pas être dans le passé.",
                code="date_in_past",
            )

        if self.petition_project.is_declaration_instruction():
            three_months_cap = three_months_from_now().date()
            if info_due_date > three_months_cap:
                raise ValidationError(
                    "La date limite ne peut pas dépasser 3 mois à compter d'aujourd'hui.",
                    code="date_exceeds_three_months",
                )

        refusal_deadline = self.applicable_refusal_deadline
        if refusal_deadline and info_due_date > refusal_deadline:
            deadline = self.refusal_deadline_display()
            raise ValidationError(
                "La date limite de réception des compléments ne peut pas être postérieure "
                f"à la date limite avant refus tacite (le {deadline}).",
                code="date_exceeds_refusal_deadline",
            )

        return info_due_date


def today_formatted():
    """[type=date] input require values formatted in iso 8601."""

    return timezone.now().date().isoformat()


def two_months_from_today():
    """Two months after today, in the project's timezone."""
    return timezone.localdate() + relativedelta(months=2)


def two_months_from_today_formatted():
    """[type=date] input require values formatted in iso 8601."""

    return two_months_from_today().isoformat()


class ResumeProcessingForm(forms.Form):
    """Resume instruction processing."""

    info_receipt_date = forms.DateField(
        label="Date de réception des pièces",
        required=True,
        initial=today_formatted,
        widget=forms.DateInput(attrs={"type": "date", "autocomplete": "off"}),
    )

    due_date = forms.DateField(
        label="Nouvelle échéance d'instruction",
        required=True,
        initial=two_months_from_today_formatted,
        widget=forms.DateInput(attrs={"type": "date", "autocomplete": "off"}),
    )

    def __init__(
        self, *args, is_declaration_instruction=False, original_due_date=None, **kwargs
    ):
        """Drop the due date field when the server sets it or nothing is postponed."""
        super().__init__(*args, **kwargs)

        # In déclaration, the agreement delay restarts on the receipt date.
        if is_declaration_instruction:
            self.fields["info_receipt_date"].label = mark_safe(
                f"{self.fields['info_receipt_date'].label}"
                '<span class="fr-hint-text">Le délai de 2 mois pour l\'accord tacite redémarre à cette date.<br/>'
                "Le demandeur recevra un nouveau récépissé de déclaration.</span>"
            )

        if is_declaration_instruction or original_due_date is None:
            del self.fields["due_date"]

    def clean_info_receipt_date(self):
        """Refuse a receipt date after today."""
        info_receipt_date = self.cleaned_data["info_receipt_date"]
        today = timezone.localdate()

        if info_receipt_date > today:
            raise ValidationError(
                "La date de réception des pièces ne peut pas être dans le futur.",
                code="date_in_future",
            )

        return info_receipt_date


USER_TYPE = (
    ("petitioner", "Demandeur"),
    ("instructor", "Instructeur"),
)


def list_moulinette_errors(moulinette):
    """Returns an invalid moulinette's errors as field-prefixed messages."""
    fields = moulinette.get_prefixed_fields()
    messages = []
    for field_name, field_errors in moulinette.form_errors.items():
        field = fields.get(field_name)
        for message in field_errors:
            if field:
                message = f"{field.label} : {message}"
            messages.append(message)

    return messages


class SimulationForm(forms.ModelForm):
    moulinette_url = forms.URLField(
        label="Lien vers la simulation",
        help_text="Collez ici le lien de la page de simulation alternative",
        required=True,
    )
    source = forms.ChoiceField(
        label="Auteur",
        choices=USER_TYPE,
        widget=forms.RadioSelect,
        help_text="Qui est à l'origine de la simulation alternative ?",
    )
    comment = forms.CharField(
        label="Commentaire",
        widget=forms.Textarea(attrs={"rows": "3"}),
        max_length=2048,
    )

    class Meta:
        model = Simulation
        fields = ["moulinette_url", "source", "comment"]

    def __init__(self, *args, project_reference=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.project_reference = project_reference
        # Store the underlying moulinette form errors
        self.moulinette_errors = []

    def clean_moulinette_url(self):
        url = self.cleaned_data["moulinette_url"]
        url = resolve_consultation_url(url)

        # Reject a url that is not a valid simulation. The underlying errors are
        # exposed so the template can list them below the field.
        moulinette_url = MoulinetteUrl(url)

        moulinette = moulinette_url.get_moulinette()
        if moulinette:
            is_valid = moulinette.is_valid()
            errors = list_moulinette_errors(moulinette)
        else:
            is_valid = False
            errors = []

        if not is_valid:
            self.moulinette_errors = errors
            raise ValidationError(
                "Il semble que l'url ne corresponde pas à une page de simulation valide.",
                code="invalid_moulinette",
            )

        url_project_reference = moulinette_url.querydict.get("project_reference")
        if (
            url_project_reference
            and self.project_reference
            and url_project_reference != self.project_reference
        ):
            other_project = (
                PetitionProject.objects.filter(reference=url_project_reference)
                .only("demarche_numerique_dossier_number")
                .first()
            )
            dossier_number = (
                format_ds_number(other_project.demarche_numerique_dossier_number)
                if other_project and other_project.demarche_numerique_dossier_number
                else url_project_reference
            )
            raise ValidationError(
                "Cette url de simulation correspond à un autre dossier "
                f"(Dossier n° {dossier_number}) que celui sur lequel vous ajoutez "
                "une simulation alternative.",
                code="mismatched_project_reference",
            )

        return moulinette_url.url


class InviteeChoices(EnrichedChoices):
    service = {
        "label": "Un service en charge de l'urbanisme (mairie, collectivité…)",
        "help_text": mark_safe(
            '<span class="fr-message fr-message--warning fr-mt-0">'
            "Pour ces services, <strong>le silence vaut refus</strong>. "
            "La mention sera ajoutée au message."
            "</span>"
        ),
    }
    other = {
        "label": "Une autre personne ou un autre service",
        "help_text": "Pour les autres destinataires, le silence vaut accord.",
    }


class BaseInvitationForm(forms.Form):
    """Pick the invitee profile, which shapes the invitation message."""

    invitee = forms.ChoiceField(
        label="Qui invitez-vous ?",
        choices=InviteeChoices,
        widget=forms.RadioSelect,
    )


class RuInvitationForm(BaseInvitationForm):
    pass


class HruInvitationForm(BaseInvitationForm):
    """For HRU dossiers, there is no invitee choice."""

    invitee = DisplayChoiceField(
        label="Qui invitez-vous ?",
        choices=(("other", "other"),),
        widget=forms.HiddenInput,
        initial="other",
    )
