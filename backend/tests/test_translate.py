"""多语种互译的纯函数测试：语言识别与目标语言自愈。"""

from app.core.translate import detect_language, resolve_target


def test_detect_language_by_script():
    assert detect_language("Regression test suites in evolving Java projects grow fast.") == "en"
    assert detect_language("回归测试套件在持续集成中增长很快，需要优先调度。") == "zh"
    assert detect_language("回帰テストスイートは進化的なJavaプロジェクトで増加する。") == "ja"
    assert detect_language("회귀 테스트 스위트는 진화하는 자바 프로젝트에서 증가한다.") == "ko"
    assert detect_language("ชุดทดสอบการถดถอยในโครงการจาวาที่พัฒนาอย่างต่อเนื่อง") == "th"
    assert detect_language("La suite di test di regressione che cresce della progetto.") == "it"


def test_resolve_target_switches_when_same_language():
    assert resolve_target("en", "zh") == "zh"
    assert resolve_target("en", "ja") == "ja"
    # 原文已是目标语言时自动对译，保证「互译」总有产出
    assert resolve_target("zh", "zh") == "en"
    assert resolve_target("en", "en") == "zh"
    assert resolve_target("ja", "ja") == "zh"
    # 非法目标语言回落到默认中文
    assert resolve_target("en", "fr") == "zh"
