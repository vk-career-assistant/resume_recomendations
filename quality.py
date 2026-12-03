"""Conservative checks for advice contradicted by clearly dated work entries."""

import re

from contracts import Analysis

MONTH_YEAR = re.compile(
    r"(?:январ|феврал|март|апрел|май|мая|июн|июл|август|сентябр|октябр|ноябр|декабр)\w*\s+\d{4}",
    re.IGNORECASE,
)


def _all_jobs_have_periods(text: str, analysis: Analysis) -> bool:
    positions = [job.position for job in analysis.profile.workExperience]
    if not positions or any(not position for position in positions):
        return False
    lines = [line.strip().casefold() for line in text.splitlines()]
    previous_position = -1
    for position in positions:
        try:
            index = lines.index(position.casefold(), previous_position + 1)
        except ValueError:
            return False
        context = " ".join(lines[max(previous_position + 1, index - 3):index])
        dates = MONTH_YEAR.findall(context)
        if len(dates) < 2 and not (dates and "настоящее время" in context):
            return False
        previous_position = index
    return True


def remove_false_date_advice(text: str, analysis: Analysis) -> Analysis:
    if not _all_jobs_have_periods(text, analysis):
        return analysis
    kept = [advice for advice in analysis.recommendations if not (
        ("опыт" in advice.casefold() or "позици" in advice.casefold())
        and ("дат" in advice.casefold() or "меся" in advice.casefold())
    )]
    return analysis.model_copy(update={"recommendations": kept}) if kept else analysis
