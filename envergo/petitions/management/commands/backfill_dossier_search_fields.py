from django.core.management.base import BaseCommand

from envergo.petitions.models import PetitionProject


class Command(BaseCommand):
    help = (
        "Fill the search fields (pétitionnaire name, structure, commune) of every dossier "
        "from its cached « Démarche numérique » data, without calling the API."
    )

    def handle(self, *args, **options):
        """Recompute the search fields of every dossier with cached data."""
        projects = (
            PetitionProject.objects.exclude(demarche_numerique_raw_dossier={})
            .select_related("department")
            .defer("department__geometry")
        )
        batch = []
        count = 0
        for project in projects.iterator(chunk_size=200):
            project.refresh_search_fields()
            batch.append(project)
            if len(batch) >= 200:
                count += self.save(batch)
                batch = []
        count += self.save(batch)

        self.stdout.write(f"{count} dossiers updated.")

    def save(self, projects):
        PetitionProject.objects.bulk_update(
            projects, ["applicant_name", "organization", "city"]
        )
        return len(projects)
