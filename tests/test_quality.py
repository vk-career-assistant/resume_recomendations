from contracts import Analysis
from quality import remove_false_date_advice


def analysis(recommendations):
    return Analysis.model_validate({
        "profile": {"desiredPosition": "ML-инженер", "experienceYears": 2.0,
                    "skills": [], "workExperience": [
                        {"position": "Data Scientist", "durationMonths": None, "description": None},
                        {"position": "Преподаватель", "durationMonths": 5, "description": None},
                    ], "education": [], "languages": [], "location": None,
                    "employmentType": None},
        "recommendations": recommendations,
    })


def test_drops_false_date_advice_when_all_jobs_have_periods():
    text = "Ноябрь 2026 — настоящее время\nКомпания\nData Scientist\nМай 2025 — Сентябрь 2025\nШкола\nПреподаватель"
    result = remove_false_date_advice(text, analysis([
        "Опыт: добавьте точные месяцы для позиций.",
        "Проекты: уточните метрики качества.",
    ]))
    assert result.recommendations == ["Проекты: уточните метрики качества."]


def test_keeps_date_advice_when_one_job_has_no_period():
    text = "Ноябрь 2026 — настоящее время\nКомпания\nData Scientist\nШкола\nПреподаватель"
    advice = ["Опыт: добавьте точные месяцы для позиций."]
    assert remove_false_date_advice(text, analysis(advice)).recommendations == advice


def test_keeps_only_advice_if_filter_would_leave_empty_list():
    text = "Ноябрь 2026 — настоящее время\nКомпания\nData Scientist\nМай 2025 — Сентябрь 2025\nШкола\nПреподаватель"
    advice = ["Опыт: добавьте точные месяцы для позиций."]
    assert remove_false_date_advice(text, analysis(advice)).recommendations == advice
