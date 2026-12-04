"""PDF -> JSON schema for the model — backed by openform-core."""

from openform.pdf.template import (
    ITEM_NUMBER,
    ROW_SUFFIX,
    SIGNATURE_TYPE,
    TYPE_TO_SCHEMA,
    _sanitize,
    add_radio_options,
    add_tooltip_descriptions,
    build_schema,
    clean_tooltip,
    create_template,
    default_table_name,
    expand_output,
    read_radio_options,
    read_tooltips,
)

__all__ = [
    "ITEM_NUMBER",
    "ROW_SUFFIX",
    "SIGNATURE_TYPE",
    "TYPE_TO_SCHEMA",
    "_sanitize",
    "add_radio_options",
    "add_tooltip_descriptions",
    "build_schema",
    "clean_tooltip",
    "create_template",
    "default_table_name",
    "expand_output",
    "read_radio_options",
    "read_tooltips",
]
