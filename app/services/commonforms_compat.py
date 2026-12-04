"""Workaround for commonforms 0.2.1 with rfdetr >= 1.9 — backed by openform-core."""

import inspect
import logging

from openform.pdf.fillable import _one_page_batches as _core_one_page_batches

logger = logging.getLogger(__name__)


def _one_page_batches(extract_widgets):
    wrapper = _core_one_page_batches(extract_widgets)
    wrapper._fireform_compat = True
    return wrapper


def patch_commonforms_detector() -> None:
    try:
        from commonforms.inference import FFDetrDetector

        extract_widgets = FFDetrDetector.extract_widgets
        if getattr(extract_widgets, "_fireform_compat", False) or getattr(
            extract_widgets, "_openform_compat", False
        ):
            return
        if "batch_size" not in inspect.signature(extract_widgets).parameters:
            raise AttributeError("extract_widgets() has no batch_size parameter")
    except (ImportError, AttributeError) as e:
        logger.warning("commonforms compat patch not applied: %s", e)
        return

    FFDetrDetector.extract_widgets = _one_page_batches(extract_widgets)
