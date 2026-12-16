"""Two-way crossposting subsystem (Site ⇄ VK / MAX) with transactional Outbox,
DataMart channel selection, ORD ``erid`` compliance and anti-echo protection.
"""
from .formatter import FormattedPost, format_publication_post
from .max_messenger import MaxConnector
from .outbox import (
    get_connector,
    process_publication_outbox,
    schedule_outbound_sync,
    should_crosspost_to_channel,
)
from .vk import VKConnector

__all__ = [
    "FormattedPost",
    "MaxConnector",
    "VKConnector",
    "format_publication_post",
    "get_connector",
    "process_publication_outbox",
    "schedule_outbound_sync",
    "should_crosspost_to_channel",
]
