from django.urls import include, path
from django.views.generic import RedirectView

from envergo.hedges.views import DossierHedgesView, SimulationHedges
from envergo.petitions.views import (
    PetitionProjectAcceptInvitation,
    PetitionProjectAutoRedirection,
    PetitionProjectCreate,
    PetitionProjectDetail,
    PetitionProjectHedgeDataExport,
    PetitionProjectInstructorAlternativeEdit,
    PetitionProjectInstructorAlternativeResultsView,
    PetitionProjectInstructorAlternativeView,
    PetitionProjectInstructorConsultationsView,
    PetitionProjectInstructorDossierDNView,
    PetitionProjectInstructorMessagerieMarkUnreadView,
    PetitionProjectInstructorMessagerieView,
    PetitionProjectInstructorNotesView,
    PetitionProjectInstructorProcedureView,
    PetitionProjectInstructorRegulationView,
    PetitionProjectInvitationTokenCreate,
    PetitionProjectInvitationTokenDelete,
    PetitionProjectList,
    PetitionProjectMoulinetteResultView,
    PetitionProjectSummaryView,
    toggle_follow_project,
)

instruction_urlpatterns = [
    path(
        "",
        PetitionProjectSummaryView.as_view(),
        name="petition_project_summary",
    ),
    path(
        "resultat-simulateur/",
        PetitionProjectMoulinetteResultView.as_view(),
        name="petition_project_moulinette_result",
    ),
    path(
        "dossier-complet/",
        PetitionProjectInstructorDossierDNView.as_view(),
        name="petition_project_instructor_dossier_complet_view",
    ),
    path(
        "dossier-ds/",
        RedirectView.as_view(
            pattern_name="petition_project_instructor_dossier_complet_view",
            permanent=True,
        ),
    ),
    path(
        "messagerie/",
        PetitionProjectInstructorMessagerieView.as_view(),
        name="petition_project_instructor_messagerie_view",
    ),
    path(
        "messagerie/marquer-nonlu/",
        PetitionProjectInstructorMessagerieMarkUnreadView.as_view(),
        name="petition_project_instructor_messagerie_mark_unread_view",
    ),
    path(
        "notes/",
        PetitionProjectInstructorNotesView.as_view(),
        name="petition_project_instructor_notes_view",
    ),
    path(
        "alternatives/",
        PetitionProjectInstructorAlternativeView.as_view(),
        name="petition_project_instructor_alternative_view",
    ),
    path(
        "alternatives/<int:simulation_id>/",
        PetitionProjectInstructorAlternativeResultsView.as_view(),
        name="petition_project_instructor_alternative_display",
    ),
    path(
        "alternatives/<int:simulation_id>/haies/",
        SimulationHedges.as_view(),
        name="petition_project_instructor_alternative_hedges",
    ),
    path(
        "alternatives/<int:simulation_id>/<str:action>/",
        PetitionProjectInstructorAlternativeEdit.as_view(),
        name="petition_project_instructor_alternative_edit",
    ),
    path(
        "procedure/",
        PetitionProjectInstructorProcedureView.as_view(),
        name="petition_project_instructor_procedure_view",
    ),
    path(
        "consultations/",
        PetitionProjectInstructorConsultationsView.as_view(),
        name="petition_project_instructor_consultations_view",
    ),
    path(
        "<slug:regulation>/",
        PetitionProjectInstructorRegulationView.as_view(),
        name="petition_project_instructor_regulation_view",
    ),
]
instruction_urlpatterns_custom_matomo = (instruction_urlpatterns, "matomo-custom")

urlpatterns = [
    path("", PetitionProjectCreate.as_view(), name="petition_project_create"),
    path("liste", PetitionProjectList.as_view(), name="petition_project_list"),
    path(
        "<slug:reference>/consultation/",
        PetitionProjectDetail.as_view(),
        name="petition_project",
    ),
    # This is another "fake" url, only for matomo tracking
    path(
        "+ref_projet+/consultation/haies/",
        RedirectView.as_view(pattern_name="home"),
        name="petition_project_hedges",
    ),
    # This is another "fake" url, only for matomo tracking
    path(
        "+ref_projet+/instruction/haies/",
        RedirectView.as_view(pattern_name="home"),
        name="instructor_view_hedges",
    ),
    # This is another "fake" url, only for matomo tracking
    path(
        "+ref_projet+/instruction/invitation/accepted",
        RedirectView.as_view(pattern_name="home"),
        name="petition_project_invitation_token_in_query",
    ),
    # This is another "fake" url, only for matomo tracking
    path(
        "+ref_projet+/instruction/invitation/expired/",
        RedirectView.as_view(pattern_name="home"),
        name="petition_project_invitation_token_expired",
    ),
    # a path that redirects to the petition project detail page without logging the event
    path(
        "<slug:reference>/auto-redirection/",
        PetitionProjectAutoRedirection.as_view(),
        name="petition_project_auto_redirection",
    ),
    # Include instruction patterns
    path(
        "<slug:reference>/instruction/",
        include(instruction_urlpatterns),
    ),
    # Fake matomo instruction patterns, using a namespace
    path(
        "+ref_projet+/instruction/",
        include(instruction_urlpatterns_custom_matomo),
    ),
    path(
        "<slug:reference>/haies/",
        DossierHedgesView.as_view(),
        name="petition_project_hedges_read_only",
    ),
    path(
        "<slug:reference>/haies.gpkg",
        PetitionProjectHedgeDataExport.as_view(),
        name="petition_project_hedge_data_export",
    ),
    path(
        "<slug:reference>/invitations/create/",
        PetitionProjectInvitationTokenCreate.as_view(),
        name="petition_project_invitation_token_create",
    ),
    path(
        "<slug:reference>/invitations/delete/",
        PetitionProjectInvitationTokenDelete.as_view(),
        name="petition_project_invitation_token_delete",
    ),
    path(
        "<slug:reference>/invitations/<slug:token>/",
        PetitionProjectAcceptInvitation.as_view(),
        name="petition_project_accept_invitation",
    ),
    path(
        "<slug:reference>/suivi/",
        toggle_follow_project,
        name="petition_project_toggle_follow",
    ),
]
