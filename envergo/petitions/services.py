import logging
import re
from dataclasses import dataclass
from textwrap import dedent
from typing import Any, List

from django.conf import settings
from django.contrib.sites.models import Site
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.module_loading import import_string

from envergo.analytics.models import Event
from envergo.analytics.utils import log_event_raw
from envergo.demarchenumerique.models import DemarcheConfig
from envergo.geodata.models import DEPARTMENT_CHOICES
from envergo.hedges.forms import MODE_DESTRUCTION_CHOICES, MODE_PLANTATION_CHOICES
from envergo.hedges.models import HedgeList
from envergo.petitions.demarche_numerique.client import (
    DemarcheNumeriqueClient,
    DemarcheNumeriqueError,
)
from envergo.petitions.demarche_numerique.models import (
    CheckboxChamp,
    Dossier,
    DossierState,
    ExplicationChampDescriptor,
    HeaderSectionChampDescriptor,
    PieceJustificativeChamp,
    YesNoChamp,
)
from envergo.users.models import User
from envergo.utils.tchap import notify
from envergo.utils.tools import display_form_details, get_base_url

logger = logging.getLogger(__name__)

# Stands in for the applicant's visitor id when their project creation was not tracked.
UNTRACKED_SUBMISSION_SESSION_KEY = "untracked_dossier_submission"


DEMARCHE_NUMERIQUE_STATUS_MAPPING = {
    ("to_be_processed", "unset"): "en_construction",
    ("to_be_processed", "express_agreement"): "en_construction",
    ("to_be_processed", "tacit_agreement"): "en_construction",
    ("to_be_processed", "opposition"): "en_construction",
    ("to_be_processed", "dropped"): "en_construction",
    ("instruction_d", "unset"): "en_instruction",
    ("instruction_d", "express_agreement"): "en_instruction",
    ("instruction_d", "tacit_agreement"): "en_instruction",
    ("instruction_d", "opposition"): "en_instruction",
    ("instruction_d", "dropped"): "en_instruction",
    ("instruction_a", "unset"): "en_instruction",
    ("instruction_a", "express_agreement"): "en_instruction",
    ("instruction_a", "tacit_agreement"): "en_instruction",
    ("instruction_a", "opposition"): "en_instruction",
    ("instruction_a", "dropped"): "en_instruction",
    ("instruction_h", "unset"): "en_instruction",
    ("instruction_h", "express_agreement"): "en_instruction",
    ("instruction_h", "tacit_agreement"): "en_instruction",
    ("instruction_h", "opposition"): "en_instruction",
    ("instruction_h", "dropped"): "en_instruction",
    ("preparing_decision", "unset"): "en_instruction",
    ("preparing_decision", "express_agreement"): "en_instruction",
    ("preparing_decision", "tacit_agreement"): "en_instruction",
    ("preparing_decision", "opposition"): "en_instruction",
    ("preparing_decision", "dropped"): "en_instruction",
    ("notification", "unset"): "en_instruction",
    ("notification", "express_agreement"): "en_instruction",
    ("notification", "tacit_agreement"): "en_instruction",
    ("notification", "opposition"): "en_instruction",
    ("notification", "dropped"): "en_instruction",
    ("closed", "express_agreement"): "accepte",
    ("closed", "tacit_agreement"): "accepte",
    ("closed", "opposition"): "refuse",
    ("closed", "dropped"): "sans_suite",
}


@dataclass
class FileInfo:
    filename: str
    content_type: str
    url: str


@dataclass
class ItemFiles:
    files: list[FileInfo]


@dataclass
class Item:
    label: str
    value: str | int | float
    unit: str | None
    comment: str | None


@dataclass
class DemarcheNumeriqueDetails:
    header_sections: list | None
    champs: list | None


def get_project_context(petition_project, moulinette) -> dict:
    """Get parts of context for instructor pages from the PetitionProject"""

    hedge_data = petition_project.hedge_data
    length_to_remove = hedge_data.length_to_remove()
    length_to_plant = hedge_data.length_to_plant()

    hedge_to_remove_by_destruction_mode = {
        mode: HedgeList(label=label) for mode, _, label in MODE_DESTRUCTION_CHOICES
    }

    for hedge in hedge_data.hedges_to_remove():
        hedge_to_remove_by_destruction_mode[hedge.mode_destruction].append(hedge)

    hedge_to_plant_properties_form = import_string(
        moulinette.config.hedge_to_plant_properties_form
    )
    plantation_details = {}
    if "mode_plantation" in hedge_to_plant_properties_form.base_fields:
        hedge_to_plant_by_plantation_mode = {
            key: HedgeList(label=label) for key, _, label in MODE_PLANTATION_CHOICES
        }

        for hedge in hedge_data.hedges_to_plant():
            if hedge.mode_plantation is not None:
                hedge_to_plant_by_plantation_mode[hedge.mode_plantation].append(hedge)

        plantation_details = {
            "plantation_only_ratio": (
                hedge_to_plant_by_plantation_mode["plantation"].length
                / length_to_remove
                if length_to_remove
                else ""
            ),
            "hedge_to_plant_by_plantation_mode": hedge_to_plant_by_plantation_mode,
        }

    context = {
        "length_to_remove": length_to_remove,
        "hedge_to_remove_by_destruction_mode": hedge_to_remove_by_destruction_mode,
        "length_to_plant": length_to_plant,
        "plantation_ratio": (
            length_to_plant / length_to_remove if length_to_remove else ""
        ),
    }
    context.update(plantation_details)

    return context


def get_context_from_dn(petition_project) -> dict:
    """Get parts of context for instructor pages from Démarche numérique"""
    # Get ds details
    config = petition_project.config
    dn_config = config.demarche_numerique_config
    dossier = get_demarche_numerique_dossier(petition_project)

    city_item = ""
    pacage_item = ""
    organization_item = ""
    usager = ""
    applicant = ""
    applicant_email = ""
    representative = ""

    display_dn_fields = dn_config.display_fields
    if (
        not display_dn_fields.get("city", None)
        or not display_dn_fields.get("organization", None)
        or not display_dn_fields.get("pacage", None)
    ):
        logger.error(
            "Missing « Démarche numérique » ids in DemarcheNumerique",
            extra={
                "demarchenumerique.id": dn_config.id,
            },
        )
        admin_url = reverse(
            "admin:demarchenumerique_demarcheconfig_change",
            args=[dn_config.id],
        )
        current_site = Site.objects.get(domain=settings.ENVERGO_HAIE_DOMAIN)
        message = render_to_string(
            "haie/petitions/mattermost_demarche_numerique_donnees_manquantes.txt",
            context={
                "department": config.department.department,
                "domain": current_site.domain,
                "admin_url": admin_url,
            },
        )
        notify(dedent(message), "haie")

    if dossier:
        city_item = get_field_data_from_dn_dossier("city", dn_config, dossier)
        organization_item = get_field_data_from_dn_dossier(
            "organization", dn_config, dossier
        )
        pacage_item = get_field_data_from_dn_dossier("pacage", dn_config, dossier)
        usager = dossier.usager.email or ""
        applicant = dossier.applicant_name or ""
        if dossier.demandeur:
            applicant_email = dossier.demandeur.email or ""
        representative = dossier.representative_name or ""

    context = {
        "demarche_numerique_dossier_number": petition_project.demarche_numerique_dossier_number,
        "demarche_numerique_number": dn_config.demarche_numerique_number,
        "ds_info": {
            "usager": usager,
            "city": city_item.value if city_item else "",
            "pacage": pacage_item.value if pacage_item else "",
            "organization": organization_item.value if organization_item else "",
            "applicant": applicant,
            "applicant_email": applicant_email,
            "representative": representative,
        },
    }

    return context


def get_field_data_from_dn_dossier(field_name, dn_config: DemarcheConfig, dossier):
    """Get field value from dossier DN related to a given config and a DN dossier
    from a petition project.

    `field_name` must be set in config.demarche_numerique.display_fields.
    """
    dn_field_id = dn_config.display_fields.get(field_name, None)
    if not dn_field_id:
        return None
    champs = dossier.champs
    field = next(
        (champ for champ in champs if champ.id == dn_field_id),
        None,
    )
    if not field:
        return None
    item = Item(
        field.label,
        get_item_value_from_ds_champ(field),
        None,
        None,
    )
    return item


def compute_instructor_informations_ds(
    petition_project,
) -> DemarcheNumeriqueDetails | None:
    """Compute ProjectDetails with instructor informations"""
    # Get ds details
    dossier = get_demarche_numerique_dossier(petition_project, force_update=True)

    if not dossier:
        return None

    demarche = dossier.demarche
    champs = dossier.champs

    header_sections, explication_champs_ids = get_header_explanation_from_ds_demarche(
        demarche
    )

    # Build champs_display list without explication_champs
    champs_display = [
        Item(
            c.label,
            get_item_value_from_ds_champ(c),
            None,
            None,
        )
        for c in champs
        if c.id not in explication_champs_ids
    ]

    ds_details = DemarcheNumeriqueDetails(
        header_sections,
        champs_display,
    )

    return ds_details


def get_messages_and_senders_from_ds(
    petition_project,
) -> (List | None, List | None, str | None):
    """Get messages and sender emails from Démarche numérique

    :param petition_project: PetitionProject object

    :return: tuple (messages list, instructor emails list, petitioner email)
    """

    # Get messages only from « Démarche numérique »
    dossier_number = petition_project.demarche_numerique_dossier_number
    dossier_with_messages = get_demarche_numerique_dossier(
        petition_project, force_update=True
    )

    if not dossier_with_messages:
        logger.error(
            f"Cannot get messages from « Démarche numérique » for dossier number {dossier_number}"
        )
        return None, None, None

    petitioner_email = dossier_with_messages.usager.email
    instructor_emails = dossier_with_messages.instructor_emails
    messages = sorted(
        dossier_with_messages.messages,
        key=lambda message: message.createdAt,
        reverse=True,
    )
    return messages, instructor_emails, petitioner_email


_PARAGRAPH_LINE_BREAK_RE = re.compile(
    r"""
        (?<!\n)         # not the end of a blank line
        \n              # the line break
        (?!             # not followed by
            [ \t]*      # optional indentation, then
            (?:
                \n      # a blank line
                |
                [-*+]\s # a bullet item
                |
                \d+\.   # a numbered item
            )
        )
    """,
    re.VERBOSE,
)


def keep_line_breaks_on_demarche_numerique(message_body):
    """Replace the line breaks inside a paragraph with <br>, for the « Démarche numérique » messagerie.

    « Démarche numérique » displays each line of a message as a separate
    paragraph, with a gap between them. A signature written on four lines would
    look like four paragraphs. Joining its lines with <br> displays them as one
    block.

    Blank lines and list items keep their line breaks, because « Démarche
    numérique » needs them to display paragraphs and lists.
    """
    unix_message_body = message_body.replace("\r\n", "\n")
    return _PARAGRAPH_LINE_BREAK_RE.sub("<br>", unix_message_body)


def send_message_dossier_ds(petition_project, message_body, attachment_file=None):
    """Send message via « Démarche numérique » API for a given dossier"""

    # Get dossier ID
    dossier_number = petition_project.demarche_numerique_dossier_number
    dossier_id = petition_project.demarche_numerique_dossier_id
    if not dossier_id or not dossier_number:
        return None

    # Send message
    ds_client = DemarcheNumeriqueClient()
    if attachment_file:
        response = ds_client.dossier_send_message(
            dossier_number, dossier_id, message_body, attachment_file
        )
    else:
        response = ds_client.dossier_send_message(
            dossier_number, dossier_id, message_body
        )

    return response


def declared_dn_field(petition_project, field_name):
    """The value the applicant declared in a display field, or "" when the dossier carries none.

    Reads the stored dossier, so it never calls the « Démarche numérique » API.
    """
    dossier = petition_project.prefetched_dossier
    if not dossier:
        return ""

    dn_config = petition_project.config.demarche_numerique_config
    item = get_field_data_from_dn_dossier(field_name, dn_config, dossier)
    return item.value if item else ""


def declared_commune(petition_project):
    """The commune the applicant declared, or "" when the dossier carries none."""
    return declared_dn_field(petition_project, "city")


def declaration_receipt_message(petition_project, received_on, due_date):
    """Render the déclaration receipt for the applicant.

    `received_on` is the day the déclaration or its additional documents reached
    the guichet.
    `due_date` ends the two month tacit agreement delay.
    """
    config = petition_project.config
    hedge_data = petition_project.hedge_data

    prohibition_period = petition_project.prohibition_period
    first_allowed_work_date = None
    if prohibition_period:
        first_allowed_work_date = prohibition_period.first_allowed_work_date(due_date)

    base_url = get_base_url(settings.ENVERGO_HAIE_DOMAIN)
    consultation_path = reverse(
        "petition_project",
        args=[petition_project.reference],
        urlconf="config.urls_haie",
    )
    consultation_url = f"{base_url}{consultation_path}"

    return render_to_string(
        "haie/petitions/declaration_receipt.txt",
        context={
            "department": petition_project.department,
            "commune": declared_commune(petition_project),
            "received_on": received_on,
            "due_date": due_date,
            "consultation_url": consultation_url,
            "hedges_to_remove": hedge_data.hedges_to_remove(),
            "hedges_to_plant": hedge_data.hedges_to_plant(),
            "hedge_types": petition_project.hedge_types,
            "prohibition_period": prohibition_period,
            "first_allowed_work_date": first_allowed_work_date,
            "config": config,
            "faq_url": settings.HAIE_FAQ_URLS["SERVICE_USERS"],
        },
    )


def attestation_non_opposition_html(petition_project, agreement_date):
    """Render the attestation de non-opposition granted by tacit agreement.

    `agreement_date` is the day silence became agreement. The attestation is dated
    that day, and works may start then, or once the prohibition period ends.
    """
    hedge_data = petition_project.hedge_data

    prohibition_period = petition_project.prohibition_period
    work_start_date = agreement_date
    if prohibition_period:
        first_allowed_work_date = prohibition_period.first_allowed_work_date(
            agreement_date
        )
        work_start_date = first_allowed_work_date or agreement_date

    base_url = get_base_url(settings.ENVERGO_HAIE_DOMAIN)
    hedges_public_path = reverse(
        "dossier_hedges_public",
        args=[petition_project.demarche_numerique_dossier_number],
        urlconf="config.urls_haie",
    )
    hedges_public_url = f"{base_url}{hedges_public_path}"

    return render_to_string(
        "haie/petitions/attestation_non_opposition.html",
        context={
            "department": petition_project.department,
            "dossier_number": petition_project.demarche_numerique_dossier_number,
            "applicant": attestation_applicant(petition_project),
            "commune": declared_commune(petition_project),
            "work_start_date": work_start_date,
            "hedges_to_remove": hedge_data.hedges_to_remove(),
            "hedges_to_plant": hedge_data.hedges_to_plant(),
            "hedge_types": petition_project.hedge_types,
            "prohibition_period": prohibition_period,
            "signed_on": agreement_date,
            "hedges_public_url": hedges_public_url,
        },
    )


def attestation_applicant(petition_project) -> str:
    """The applicant name the attestation shows. An official act must name its applicant."""
    dossier = petition_project.prefetched_dossier
    if dossier is None:
        raise ValueError(
            f"Dossier {petition_project.reference}: no cached « Démarche numérique » "
            "dossier to read the applicant from."
        )

    applicant_name = dossier.applicant_name
    if applicant_name is None:
        raise ValueError(
            f"Dossier {petition_project.reference}: the applicant has no name."
        )
    return applicant_name


def attestation_non_opposition_pdf(petition_project, agreement_date) -> bytes:
    """Render the attestation de non-opposition as a PDF document."""
    # Imported here: WeasyPrint loads native libraries that only this rendering needs.
    from envergo.petitions.pdf import render_pdf

    html = attestation_non_opposition_html(petition_project, agreement_date)
    return render_pdf(html)


def get_item_value_from_ds_champ(champ):
    """get item value from a dossier champ
    Ok better to do with yesno filter…
    """

    value = champ.stringValue or ""

    if isinstance(champ, CheckboxChamp):
        if champ.stringValue == "true":
            value = "oui"
        else:
            value = "non"
    elif isinstance(champ, YesNoChamp):
        if champ.stringValue == "true":
            value = "oui"
        else:
            value = "non"
    elif isinstance(champ, PieceJustificativeChamp):
        pieces = champ.files or []
        value = ItemFiles(
            [
                FileInfo(
                    p.filename,
                    p.contentType,
                    p.url,
                )
                for p in pieces
            ]
        )

    return value


def get_header_explanation_from_ds_demarche(demarche):
    """Get header sections and explanation from demarche champDescriptors"""

    champ_descriptors = demarche.revision.champDescriptors
    header_sections = []
    explication_champs = []

    if champ_descriptors:
        for champ_descriptor in champ_descriptors:
            if isinstance(champ_descriptor, HeaderSectionChampDescriptor):
                label = champ_descriptor.label
                header_sections.append(label)
            if isinstance(champ_descriptor, ExplicationChampDescriptor):
                champ_id = champ_descriptor.id
                explication_champs.append(champ_id)

    return header_sections, explication_champs


def dossier_submission_alert(petition_project, dossier: dict) -> str:
    """The team alert announcing that the applicant just submitted the dossier."""
    usager_email = (
        dossier["usager"]["email"]
        if "usager" in dossier and "email" in dossier["usager"]
        else "non renseigné"
    )

    return render_to_string(
        "haie/petitions/mattermost_dossier_submission_notif.txt",
        context={
            "department": project_department_name(petition_project),
            "dossier_number": petition_project.demarche_numerique_dossier_number,
            "created_at": petition_project.created_at.date(),
            "instructor_url": project_instructor_url(petition_project),
            "admin_url": project_admin_url(petition_project),
            "usager_email": usager_email,
            "length_to_remove": petition_project.hedge_data.length_to_remove(),
        },
    )


def dossier_state_changed_outside_guh_alert(petition_project, dossier: dict) -> str:
    """The team alert reporting a state change made on « Démarche numérique », bypassing the guichet."""
    demarche_number = (
        dossier["demarche"]["number"]
        if "demarche" in dossier and "number" in dossier["demarche"]
        else "Numéro inconnu"
    )
    demarche_numerique_url = petition_project.get_demarche_numerique_instructor_url(
        demarche_number
    )

    return render_to_string(
        "haie/petitions/mattermost_dossier_state_updated_outside_of_guh.txt",
        context={
            "department": project_department_name(petition_project),
            "instructor_url": project_instructor_url(petition_project),
            "ds_url": demarche_numerique_url,
            "admin_url": project_admin_url(petition_project),
        },
    )


def log_dossier_submission_event(petition_project):
    """Log the dépôt analytics event under the visitor who created the project."""
    creation_event = (
        Event.objects.order_by("-date_created")
        .filter(
            metadata__reference=petition_project.reference,
            category="demande",
            event="creation",
        )
        .first()
    )
    if not creation_event:
        logger.warning(
            f"Unable to find creation event for project {petition_project.reference}. "
            f"The submission event will be logged with a mocked session key.",
            extra={
                "project": petition_project,
                "session_key": UNTRACKED_SUBMISSION_SESSION_KEY,
            },
        )
    visitor_id = (
        creation_event.session_key
        if creation_event
        else UNTRACKED_SUBMISSION_SESSION_KEY
    )

    haie_site = Site.objects.get(domain=settings.ENVERGO_HAIE_DOMAIN)
    applicant = User(is_staff=False)
    log_event_raw(
        "demande",
        "depot",
        visitor_id,
        applicant,
        haie_site,
        **petition_project.get_log_event_data(),
    )


def project_department_name(petition_project):
    """The project's department name, or its code when the code is unknown."""
    department_code = petition_project.get_department_code()
    return dict(DEPARTMENT_CHOICES).get(department_code, department_code)


def project_instructor_url(petition_project):
    """Absolute URL of the project's instruction page."""
    path = reverse(
        "petition_project_summary",
        kwargs={"reference": petition_project.reference},
        urlconf="config.urls_haie",
    )
    return f"{get_base_url(settings.ENVERGO_HAIE_DOMAIN)}{path}"


def project_admin_url(petition_project):
    """Absolute URL of the project's admin page."""
    path = reverse(
        "admin:petitions_petitionproject_change",
        args=[petition_project.pk],
        urlconf="config.urls_haie",
    )
    return f"{get_base_url(settings.ENVERGO_HAIE_DOMAIN)}{path}"


def get_demarche_numerique_dossier(
    petition_project,
    force_update: bool = False,
) -> Dossier | None:
    """Get dossier from « Démarche numérique » either from DB if it is up to date, or from « Démarche numérique » API.

    args:
        petition_project: The petition project to update with the fetched details.
        force_update: If True, forces an update from « Démarche numérique » even if the last sync is recent.
    returns:
        Dossier object if found, None otherwise.
    """
    if force_update or petition_project.needs_demarche_numerique_sync:
        # If the last sync is older than one hour, we fetch the dossier from « Démarche numérique »
        dossier_number = petition_project.demarche_numerique_dossier_number
        ds_client = DemarcheNumeriqueClient()
        dossier_as_dict = ds_client.get_dossier_with_messages(dossier_number)

        if dossier_as_dict is not None:
            # we have got a dossier from « Démarche numérique » for this petition project,
            # let's synchronize project
            petition_project.synchronize_with_demarche_numerique(dossier_as_dict)
        elif petition_project.is_dossier_submitted:
            # No dossier, whether missing or unreachable (the client reports the cause).
            # A draft dossier may legitimately be missing, a submitted one should exist
            logger.error(
                "Could not get the dossier of a submitted petition project from « Démarche numérique »",
                extra={
                    "petition_project": petition_project.reference,
                    "dossier_number": dossier_number,
                },
            )
    else:
        # If the last sync is recent, we can use the cached dossier from the petition project
        dossier_as_dict = petition_project.demarche_numerique_raw_dossier

    dossier = Dossier.from_dict(dossier_as_dict) if dossier_as_dict else None
    return dossier


def update_demarche_numerique_status(petition_project, new_status):
    client = DemarcheNumeriqueClient()

    if petition_project.demarche_numerique_dossier_id is None:
        # Ensure that we have the dossier first because we need its id
        get_demarche_numerique_dossier(petition_project, force_update=True)

        if petition_project.demarche_numerique_dossier_id is None:
            # This dossier cannot be fetched on « Démarche numérique », maybe it is in draft.
            # We cannot update its status.
            raise ValueError(
                "Cannot update status of a dossier without « Démarche numérique » id"
            )

    if new_status == DossierState.en_construction.value:
        response = client.pass_back_dossier_under_construction(
            petition_project.reference,
            petition_project.demarche_numerique_dossier_id,
        )
    elif new_status == DossierState.en_instruction.value:
        if petition_project.demarche_numerique_state in [
            DossierState.accepte.value,
            DossierState.refuse.value,
            DossierState.sans_suite.value,
        ]:
            response = client.pass_back_dossier_to_instruction(
                petition_project.reference,
                petition_project.demarche_numerique_dossier_id,
            )
        else:
            response = client.pass_dossier_to_instruction(
                petition_project.reference,
                petition_project.demarche_numerique_dossier_id,
            )
    elif new_status == DossierState.accepte.value:
        response = client.accept_dossier(
            petition_project.reference,
            petition_project.demarche_numerique_dossier_id,
        )
    elif new_status == DossierState.refuse.value:
        response = client.refuse_dossier(
            petition_project.reference,
            petition_project.demarche_numerique_dossier_id,
            "La demande a été refusée. Consulter la messagerie pour plus de précisions.",
        )
    elif new_status == DossierState.sans_suite.value:
        response = client.close_dossier(
            petition_project.reference,
            petition_project.demarche_numerique_dossier_id,
            "La demande a été classée sans suite. Consulter la messagerie pour plus de précisions.",
        )
    else:
        raise ValueError(f"Unknown status {new_status}")

    if response:
        # The guichet made this change. A full sync has nothing to detect.
        petition_project.update_cache_after_guichet_state_change(response["dossier"])
    else:
        # update failed, notification should have been sent by the « Démarche numérique » client
        raise DemarcheNumeriqueError(
            "", {}, "Unable to update status on « Démarche numérique »"
        )


class PetitionProjectCreationProblem:
    """An object to store a problem during the creation of a petition project"""

    def __init__(self, key, extra: dict[str, Any] = dict, is_fatal=False):
        self.key = key
        self.extra = extra
        self.is_fatal = is_fatal

    def compute_message(self, index):
        return render_to_string(
            "haie/petitions/mattermost_project_creation_problem.txt",
            context={
                "index": index,
                "problem": self,
            },
        )


class PetitionProjectCreationAlert(List[PetitionProjectCreationProblem]):
    """This class list all the problems that occured during the creation of a petition project.
    It can then be used to generate a notification to send to the admin."""

    def __init__(self, request):
        super().__init__()
        self.request = request
        self._config = None
        self._petition_project = None
        self._form = None
        self._user_error_reference = None

    @property
    def petition_project(self):
        return self._petition_project

    @petition_project.setter
    def petition_project(self, value):
        self._petition_project = value

    @property
    def config(self):
        return self._config

    @config.setter
    def config(self, value):
        self._config = value

    @property
    def form(self):
        return self._form

    @form.setter
    def form(self, value):
        self._form = value

    @property
    def user_error_reference(self):
        return self._user_error_reference

    @user_error_reference.setter
    def user_error_reference(self, value):
        self._user_error_reference = value

    def append(self, item: PetitionProjectCreationProblem) -> None:
        if not isinstance(item, PetitionProjectCreationProblem):
            raise TypeError("Only Alert instances can be added to AlertList")
        super().append(item)

    def compute_message(self):
        config_url, config_department = None, None

        if self.config:
            config_relative_url = reverse(
                "admin:moulinette_confighaie_change", args=[self.config.id]
            )
            config_url = self.request.build_absolute_uri(config_relative_url)
            config_department = self.config.department

        if self._petition_project:
            projet_relative_url = reverse(
                "admin:petitions_petitionproject_change",
                args=[self._petition_project.id],
            )
            projet_url = self.request.build_absolute_uri(projet_relative_url)
            dossier_url = self._petition_project.demarche_numerique_petitioner_url
            if self.config:
                dossier_url = (
                    self._petition_project.get_demarche_numerique_instructor_url(
                        self.config.demarche_numerique_config.demarche_numerique_number
                    )
                )

            message = render_to_string(
                "haie/petitions/mattermost_project_creation_anomalie.txt",
                context={
                    "projet_url": projet_url,
                    "config": self.config,
                    "config_url": config_url,
                    "dossier_url": dossier_url,
                    "demarche_numerique_dossier_number": self._petition_project.demarche_numerique_dossier_number,
                },
            )
        else:
            message = render_to_string(
                "haie/petitions/mattermost_project_creation_erreur.txt",
                context={
                    "config_url": config_url,
                    "department": config_department,
                    "user_error_reference": self.user_error_reference.upper(),
                    "form": display_form_details(self.form),
                },
            )

        index = 0
        for alert in self:
            index = index + 1
            message = message + "\n" + alert.compute_message(index)

        return message
