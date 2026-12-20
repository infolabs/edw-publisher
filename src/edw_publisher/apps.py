from django.apps import AppConfig


class EdwPublisherConfig(AppConfig):
    """Package app: templates, template tags, views, commands.

    The package owns no tables. Every model is an abstract base materialised by
    the site app whose label equals ``EDW_APP_LABEL`` (the django-edw pattern),
    so migrations live in the site project.
    """

    name = "edw_publisher"
    label = "edw_publisher"
    verbose_name = "EDW Publisher"
    default_auto_field = "django.db.models.AutoField"

    def ready(self) -> None:
        from .knowledge import signals as knowledge_signals

        knowledge_signals.connect_knowledge_signals()
