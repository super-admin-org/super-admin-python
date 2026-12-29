from __future__ import annotations

from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser

from ..... import cli


class Command(BaseCommand):
    help = "Super Admin: " + ", ".join(name for name, _ in cli.COMMANDS)

    def add_arguments(self, parser: CommandParser) -> None:
        cli.add_commands(parser, with_target=False)

    def handle(self, *args: Any, **options: Any) -> None:
        target = getattr(settings, "SUPER_ADMIN", "")
        if not target:
            raise CommandError('Set SUPER_ADMIN = "yourproject.panel:admin" in your settings.')
        try:
            done = cli.run(cli.load(target), cli.argparse.Namespace(**options))
        except ValueError as error:
            raise CommandError(str(error)) from error
        self.stdout.write("\n".join(done))
