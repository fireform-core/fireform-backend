import logging
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlmodel import Session

from app.api.schemas.enums import LLMProvider
from app.core import paths
from app.core.config import DATA_DIR, FIREFORM_DESKTOP
from app.core.errors.base import AppError
from app.db.repositories import (
    create_form,
    create_input,
    get_current_profile,
    get_form_submission,
    get_submissions,
    get_submissions_with_template,
    input_exists,
)
from app.models import FormSubmission, Template
from app.models.models import Profile
from app.services import deletion, llm
from app.services.form_filler import filler
from app.services.input import InputService
from app.services.pdf_signer import sign_pdf_if_configured

logger = logging.getLogger(__name__)

# Common words to leave out of the common terms, for every supported language
_STOPWORDS = {
    "en": {
        "the", "and", "a", "of", "to", "in", "is", "that", "it", "was", "for", "on",
        "as", "with", "by", "at", "an", "be", "this", "are", "from", "or", "have",
        "has", "had", "but", "not", "he", "she", "they", "we", "i", "you", "my", "his",
        "her", "their", "our", "me", "him", "them", "us", "about", "there", "their",
        "were", "been", "would", "could", "should", "will", "can", "no", "yes", "any",
        "so", "very", "patient", "presents", "with", "reported", "history", "shows",
        "left", "right", "pain", "due", "after", "before", "emergency", "department",
        "medical", "clinical",
    },
    "es": {
        "el", "la", "los", "las", "un", "una", "uno", "de", "del", "a", "al", "en", "y",
        "o", "que", "se", "su", "sus", "le", "les", "lo", "nos", "con", "por", "para",
        "sin", "sobre", "entre", "desde", "hasta", "durante", "tras", "antes", "después",
        "cuando", "donde", "como", "porque", "debido", "pero", "más", "muy", "también",
        "no", "este", "esta", "estos", "estas", "ese", "esa", "todo", "toda", "todos",
        "todas", "es", "son", "ser", "sido", "era", "eran", "fue", "fueron", "está",
        "están", "estaba", "estaban", "ha", "han", "hemos", "había", "habían", "hay",
        "hubo",
    },
    "ca": {
        "el", "la", "els", "les", "un", "una", "uns", "unes", "de", "del", "dels", "a",
        "al", "als", "en", "i", "o", "que", "es", "se", "hi", "li", "ens", "seu", "seva",
        "seus", "seves", "amb", "per", "pel", "pels", "sense", "sobre", "entre", "des",
        "fins", "durant", "abans", "després", "quan", "on", "com", "perquè", "però",
        "més", "molt", "també", "no", "aquest", "aquesta", "aquests", "aquestes", "això",
        "tot", "tota", "tots", "totes", "és", "són", "ser", "era", "eren", "està",
        "estan", "estat", "estava", "estaven", "ha", "han", "hem", "haver", "havia",
        "havien", "va", "van", "vam", "vaig",
    },
    "hi": {
        "और", "के", "की", "को", "का", "से", "में", "पर", "है", "हैं", "था", "थे", "थी",
        "थीं", "यह", "वह", "इस", "उस", "इन", "उन", "एक", "लिए", "द्वारा", "साथ", "गया",
        "गई", "गए", "किया", "होगा", "करने", "कहा", "बताया", "सभी", "कुछ", "कोई", "नहीं",
        "लेकिन", "तथा", "एवं", "जब", "तब", "जहाँ", "यहाँ", "वहाँ", "कहाँ", "क्यों", "कैसे",
        "अपना", "अपने", "अपनी", "हुआ", "हुई", "हुए", "रहा", "रही", "रहे", "सकता", "सकती",
        "सकते", "पास", "बाद", "पहले", "बिना", "भी", "ही", "तो", "जो", "जिसे", "जिसने",
        "होता", "होती", "होते",
    },
    "zh-Hans": {
        "的", "了", "在", "是", "和", "与", "及", "或", "等", "于", "已", "被", "将", "把",
        "从", "并", "而", "但", "为", "也", "都", "仍", "该", "此", "这", "那",
        "我们", "他们", "它们", "这个", "那个", "这些", "那些", "进行", "发生", "出现",
        "以及", "因为", "所以", "但是", "如果", "已经", "正在", "没有", "可以", "需要",
        "报告", "表示", "目前", "随后", "因此", "其中", "同时", "通过",
    },
    "fr": {
        "le", "la", "les", "un", "une", "des", "du", "de", "au", "aux", "en", "à",
        "dans", "par", "pour", "avec", "sans", "sur", "sous", "entre", "vers", "chez",
        "et", "ou", "où", "mais", "donc", "ni", "car", "si", "que", "qui", "quoi",
        "dont", "ce", "cet", "cette", "ces", "se", "sa", "son", "ses", "leur", "leurs",
        "mon", "ma", "mes", "nos", "vos", "il", "elle", "ils", "elles", "on", "nous",
        "vous", "est", "sont", "était", "étaient", "été", "être", "ont", "avait",
        "avaient", "avoir", "fait", "plus", "très", "tout", "tous", "toute", "toutes",
        "autre", "autres", "comme", "après", "avant", "pendant", "depuis", "jusqu",
        "déjà", "aussi", "bien", "ne", "pas", "non", "oui", "aujourd", "hui",
    },
    "pt-BR": {
        "o", "a", "os", "as", "um", "uma", "uns", "umas", "de", "do", "da", "dos",
        "das", "no", "na", "nos", "nas", "ao", "aos", "à", "às", "em", "por", "pelo",
        "pela", "pelos", "pelas", "para", "com", "sem", "sob", "sobre", "entre", "até",
        "após", "antes", "durante", "desde", "e", "ou", "mas", "porém", "contudo",
        "todavia", "entretanto", "porque", "pois", "como", "quando", "onde", "que",
        "quem", "qual", "quais", "cujo", "cuja", "cujos", "cujas", "se", "este",
        "esta", "estes", "estas", "isto", "esse", "essa", "esses", "essas", "isso",
        "aquele", "aquela", "aqueles", "aquelas", "aquilo", "ele", "ela", "eles",
        "elas", "nós", "você", "vocês", "seu", "sua", "seus", "suas", "meu", "minha",
        "meus", "minhas", "nosso", "nossa", "nossos", "nossas", "é", "são", "ser",
        "era", "eram", "foi", "foram", "está", "estão", "estava", "estavam", "estar",
        "tem", "têm", "tinha", "tinham", "ter", "teve", "tiveram", "há", "havia",
        "houve", "já", "não", "sim", "muito", "muita", "muitos", "muitas", "mais",
        "menos", "também", "ainda", "então", "aqui", "ali", "lá", "tudo", "todo",
        "toda", "todos", "todas", "outro", "outra", "outros", "outras", "mesmo",
        "mesma", "mesmos", "mesmas", "pode", "podem",
    },
}

# Spanish, Catalan, French, or Portuguese stop words that are real words in an English report
# (e.g. a van, ALS, car, do, DOS, era, hay, per, plus, pour, son). They don't count when
# guessing the language, so short English notes keep them.
_ALSO_ENGLISH = {
    "als", "car", "do", "dos", "era", "hay", "per", "plus", "pour", "son", "van",
}

# Devanagari combining marks (vowel signs, nukta, anusvara, visarga, virama) so
# Python's re engine keeps whole Hindi words intact instead of splitting at matras.
_DEVANAGARI_MARKS = "\u0900-\u0903\u093a-\u094f\u0951-\u0957\u0962-\u0963"
_HAN_RANGE = "\u4e00-\u9fff"

# Letters of any non-Han script plus optional Devanagari combining marks. Catalan also
# has "·" inside words, like in "col·lisió".
_WORD_UNIT = rf"(?:[^\W\d_{_HAN_RANGE}][{_DEVANAGARI_MARKS}]*)+"
_WORD = re.compile(
    rf"(?<![^\W{_HAN_RANGE}])(?<![{_DEVANAGARI_MARKS}])"
    rf"{_WORD_UNIT}(?:·{_WORD_UNIT})*"
    rf"(?![^\W{_HAN_RANGE}])(?![{_DEVANAGARI_MARKS}])"
)
_HAN_RUN = re.compile(rf"[{_HAN_RANGE}]+")
# Unambiguous Mandarin stop particles and connectors to segment unspaced Han runs
# without adding heavy NLP dependencies or altering Latin/Devanagari tokenization.
_ZH_SPLIT_TERMS = sorted(
    _STOPWORDS["zh-Hans"] - {"等", "这", "那", "此", "该", "为", "从", "于"},
    key=len,
    reverse=True,
)
_ZH_STOP_SPLIT = re.compile("|".join(re.escape(term) for term in _ZH_SPLIT_TERMS))


def _get_terms(narrative: str) -> list[str]:
    """Words of a narrative that can be common terms (2-15 chars for Hanzi, 3-15 otherwise)."""
    lowered = narrative.lower()
    words = _WORD.findall(lowered)
    # The language isn't stored, so use the list that matches the most words (English on a tie)
    stopwords = max(_STOPWORDS.values(), key=lambda s: len((s - _ALSO_ENGLISH).intersection(words)))
    terms = [w for w in words if 3 <= len(w) <= 15 and w not in stopwords]

    zh_stops = _STOPWORDS["zh-Hans"]
    for run in _HAN_RUN.findall(lowered):
        for chunk in _ZH_STOP_SPLIT.split(run):
            if 2 <= len(chunk) <= 15 and chunk not in zh_stops:
                terms.append(chunk)
    return terms


class FormService:
    def __init__(self):
        self.input_service = InputService()

    def fill_form(
        self,
        session: Session,
        template: Template,
        input_id: UUID | None = None,
        input_text: str | None = None,
        provider: LLMProvider | None = None,
        model: str | None = None,
        language: str = "en",
        include_profile_context: bool = False,
    ) -> FormSubmission:
        # Before anything is stored, so a bad pick leaves no stray input behind
        registry = llm.effective_registry(session)
        choice = registry.resolve(provider, model)
        if input_id is not None and not input_text:
            transcript = self.input_service.resolve_transcript(session, input_id)
        elif input_text:
            transcript = input_text
            if input_id is None:
                from app.api.schemas.enums import InputStatus, InputType
                from app.models import Input
                input_record = Input(
                    input_type=InputType.text,
                    status=InputStatus.ready,
                    transcript=input_text,
                    character_count=len(input_text),
                    word_count=len(input_text.split()),
                )
                input_id = create_input(session, input_record).input_id
        else:
            raise AppError("Either input_id or input_text is required", status_code=422, error_code="VALIDATION_ERROR")
        profile = get_current_profile(session) if include_profile_context else None
        return self.fill_and_persist(
            session,
            template,
            transcript,
            input_id,
            choice.model,
            choice.provider,
            registry=registry,
            language=language,
            profile=profile,
        )

    def fill_and_persist(
        self,
        session: Session,
        template: Template,
        transcript: str,
        input_id: UUID,
        model: str | None = None,
        provider: LLMProvider | None = None,
        registry=None,
        language: str = "en",
        profile: Profile | None = None,
    ) -> FormSubmission:
        registry = registry or llm.effective_registry(session)
        resolved_pdf = paths._resolve_project_file(template.pdf_path)
        if not resolved_pdf.is_file():
            # The template row is there but its PDF was moved or deleted on disk
            raise AppError(
                f"PDF for template {template.id} not found at {template.pdf_path}",
                status_code=404,
                error_code="TEMPLATE_PDF_NOT_FOUND",
                detail={"template_id": template.id, "pdf_path": template.pdf_path},
            )

        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        # Fills can start in the same second (the worker runs several at once), so
        # the time alone would let one submission overwrite another's PDF.
        out_name = f"{resolved_pdf.stem}_{timestamp}_{uuid4().hex[:8]}_filled.pdf"
        if FIREFORM_DESKTOP:
            # In desktop mode PROJECT_ROOT is the PyInstaller temp dir; write
            # filled PDFs to the persistent DATA_DIR so they survive restarts.
            out_dir = DATA_DIR / "outputs"
            out_dir.mkdir(parents=True, exist_ok=True)
            out_target = out_dir / out_name
        else:
            out_target = resolved_pdf.parent / out_name

        filler.fill(
            pdf_path=str(resolved_pdf),
            narrative=transcript,
            out_path=str(out_target),
            provider=provider,
            model=model,
            description=template.description,
            registry=registry,
            language=language,
            profile=profile,
        )
        signing_warning: str | None = None
        try:
            sign_pdf_if_configured(out_target)
        except Exception as exc:
            logger.warning(
                "PDF signing failed for %s; keeping unsigned PDF: %s",
                out_target,
                exc,
            )
            signing_warning = f"PDF was filled, but digital signing failed: {exc}"

        relative_out = paths.make_storable_path(out_target)

        # Filling takes a while, and the input can be deleted in the meantime
        if input_id is not None and not input_exists(session, input_id):
            input_id = None
        owner = get_current_profile(session)
        submission = FormSubmission(
            template_id=template.id,
            input_id=input_id,
            profile_id=owner.profile_id if owner else None,
            input_text=transcript,
            output_pdf_path=relative_out,
        )
        created = create_form(session, submission)
        if signing_warning is not None:
            object.__setattr__(created, "_signing_warning", signing_warning)
        return created


    def list_submissions(self, session: Session) -> list[dict]:
        results = get_submissions(session)
        profile = get_current_profile(session)
        return [
            {
                "id": sub.id,
                "template_id": sub.template_id,
                "template_name": name or "Unknown Template",
                "input_text": sub.input_text,
                "output_pdf_path": sub.output_pdf_path,
                "created_at": sub.created_at.isoformat() if sub.created_at else None,
                "can_delete": deletion.is_own(sub, profile),
            }
            for sub, name in results
        ]

    def get_analytics(self, session: Session) -> dict:
        results = get_submissions_with_template(session)

        total_submissions = len(results)

        template_counts = Counter()
        daily_counts = Counter()
        words = []

        for sub, name in results:
            template_name = name or "Unknown Template"
            template_counts[template_name] += 1

            if sub.created_at:
                daily_counts[sub.created_at.date()] += 1

            if sub.input_text:
                words.extend(_get_terms(sub.input_text))

        # Days without submissions are in the list too, so the chart shows them as 0
        sorted_daily = []
        if daily_counts:
            day, last_day = min(daily_counts), max(daily_counts)
            while day <= last_day:
                sorted_daily.append({"date": day.isoformat(), "count": daily_counts[day]})
                day += timedelta(days=1)

        sorted_templates = [
            {"template_name": k, "count": v, "percentage": round(100 * v / total_submissions, 1)}
            for k, v in template_counts.most_common()
        ]
        common_terms = [{"word": k, "count": v} for k, v in Counter(words).most_common(12)]
        active_days = len(daily_counts)

        return {
            "total_submissions": total_submissions,
            "active_days": active_days,
            "average_per_active_day": round(total_submissions / active_days, 1) if active_days else 0,
            "busiest_day": max(sorted_daily, key=lambda d: d["count"], default=None),
            "by_template": sorted_templates,
            "by_date": sorted_daily,
            "common_terms": common_terms,
        }

    def delete_submission(self, session: Session, submission_id: int, own_only: bool = False) -> None:
        """Delete a submission and every copy of its narrative.

        ``own_only`` refuses submissions that belong to another profile.
        """
        submission = get_form_submission(session, submission_id)
        if not submission:
            raise AppError("Submission not found", status_code=404, error_code="SUBMISSION_NOT_FOUND")
        if own_only and not deletion.is_own(submission, get_current_profile(session)):
            raise AppError(
                "This submission belongs to another profile",
                status_code=403,
                error_code="SUBMISSION_NOT_OWNED",
            )
        deletion.delete_submissions(session, [submission])

    def purge_submissions(
        self,
        session: Session,
        retention_days: int | None,
        own_only: bool = False,
        dry_run: bool = False,
    ) -> deletion.PurgeResult:
        """Delete submissions older than ``retention_days``, or all of them if it is None."""
        cutoff = None
        if retention_days is not None:
            cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
        owner = get_current_profile(session) if own_only else None
        return deletion.purge(session, cutoff, owner=owner, own_only=own_only, dry_run=dry_run)
