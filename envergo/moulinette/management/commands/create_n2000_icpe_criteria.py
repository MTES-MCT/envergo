"""
Commande one-off pour créer ou ajuster les critères "ICPE E sur site N2000".
Peut être exécutée plusieurs fois si de nouveaux périmètres sont créés ou pour corriger plusieurs critères d'un coup.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from envergo.moulinette.models import Criterion, Perimeter, Regulation

EVALUATOR = "envergo.moulinette.regulations.natura2000.IcpeEInNatura2000"


class Command(BaseCommand):
    help = "Crée les critères « ICPE sur site Natura 2000 » pour tous les périmètres N2000 existants"

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Vérifie les prérequis sans modifier la base de données",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        self.dry_run = options["dry_run"]

        try:
            regulation = Regulation.objects.get(regulation="natura2000")
            self.create_or_update_criteria(self, regulation)
        except Exception as e:
            self.stderr.write(
                self.style.ERROR(
                    f"\n=== Échec de la transaction, toutes les modifications "
                    f"ont été annulées : {e} ==="
                )
            )
            raise

        if self.dry_run:
            transaction.set_rollback(True)
            self.stdout.write(
                self.style.SUCCESS(
                    "\n=== Dry run terminé, toutes les modifications ont été annulées ==="
                )
            )

    def create_or_update_criteria(self, regulation):
        count_new_criteria = 0
        for perimeter in Perimeter.objects.filter(
            regulations__regulation="natura2000", is_activated=True
        ):
            _, created = Criterion.objects.update_or_create(
                evaluator=EVALUATOR,
                activation_map=perimeter.activation_map,
                regulation=regulation,
                defaults={
                    "backend_title": f"N2000 > ICPE sur site N2000 ({perimeter.backend_name})",
                    "title": "ICPE sur site Natura 2000",
                    "perimeter": perimeter,
                    "activation_distance": 0,
                },
            )
            if created:
                count_new_criteria += 1
        self.stdout.write(
            self.style.SUCCESS(
                f"\n=== {count_new_criteria} nouveaux critères sauvegardés en base ==="
            )
        )
