"""Learning questions, activities and assessment criteria offered by the personal coach."""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Unit:
    key: str
    title: str
    question: str
    goal: str
    subject: str
    focus: str
    rubric: tuple[str, ...]
    prompts: tuple[str, str]
    activity: str
    extra: str
    review: str
    retry: str
    clarify: str
    direct_terms: str = ""
    preparation: str = ""
    second_rubric: tuple[str, ...] = ()

    def matches(self, text):
        return bool(re.search(self.subject, text, re.I) and re.search(self.focus, text, re.I))

    def question_terms(self, text):
        if self.direct_terms:
            pattern = self.direct_terms
        elif self.matches(text):
            pattern = f"(?:{self.subject})|(?:{self.focus})"
        else:
            return []
        return list(dict.fromkeys(m[0] for m in re.finditer(pattern, text, re.I)))


ORDERS = Unit(
    "orders", "주문당 판매량", "주문 수가 다른 두 매장의 주문당 판매량을 어떻게 비교할까?",
    "두 매장의 주문당 판매량을 계산하고, 매장마다 어떤 수로 나누는지 설명한다.",
    "주문", r"판매\s*량|판매\s*수량|주문당\s*(수량|몇\s*개)",
    ("주문당 판매량이 높은 매장을 고른다.", "두 매장의 주문당 수량을 각각 계산한다.",
     "각 매장의 총판매량을 그 매장의 주문 건수로 나누는 이유를 설명한다."),
    ("각 수는 주문 한 건의 판매 수량입니다. 어느 매장의 주문당 판매량이 높은가요? 두 평균과 나눈 이유를 적어 주세요.",) * 2,
    "표에서 두 평균을 구하고 분모를 설명하기", "한 주문의 수량을 바꿔 두 평균을 다시 비교하기",
    "두 매장 각각의 총수량과 주문 건수를 먼저 적어 보세요. 총수량을 건수로 나누면 어느 매장이 높은가요?",
    "각 매장에 주문 수만큼 빈 접시를 그려 보세요. 총판매량을 접시마다 똑같이 나눈 뒤 한 접시의 양을 비교해 보세요.",
    "같은 표에서 빠진 부분을 보충해 주세요. 각 매장의 주문당 수량은 얼마이고, 무엇으로 나눴나요?",
    direct_terms=r"주문(?:당)?",
)
CHARTS = Unit(
    "chart-choice", "데이터 시각화", "Tableau에서 항목별 수량을 비교하려면 어떤 차트를 선택하고 필드를 어떻게 배치할까?",
    "범주별 수량을 비교하는 차트를 설계하고 범주·수치의 표현과 선택 이유를 설명한다.",
    r"tableau|태블로|데이터\s*시각화|막대\s*(차트|그래프)", r"tableau|태블로|시각화|차트|그래프",
    ("항목별 수량 비교에 적합한 차트를 제안한다.", "범주와 수치가 차트의 어디에 표현되는지 각각 설명한다.",
     "해당 표현으로 항목 간 수량 차이를 비교할 수 있는 이유를 설명한다."),
    ("책 세 권의 대출 횟수는 각각 8회, 15회, 10회입니다. 책별 차이가 보이도록 차트 종류와 필드 배치, 선택 이유를 적어 보세요.",
     "세 도서관의 방문자 수는 각각 35명, 20명, 48명입니다. 한눈에 비교할 차트를 설계하고 어떤 표시로 차이를 읽는지 설명해 보세요."),
    "차트를 스케치하고 범주와 수치가 표시되는 위치 설명하기", "범주 순서를 바꿔도 비교가 되는지 확인하기",
    "표에서 이름과 숫자를 따로 표시하세요. 이름마다 숫자를 어떻게 같은 척도에 놓을 수 있을까요?",
    "같은 눈금의 종이띠 세 개로 각 수량을 나타내 보세요. 길이를 비교할 때 시작점을 어떻게 정하면 될까요?",
    "빠진 설명을 보충해 주세요. 무엇이 항목을 구별하고, 어떤 표시로 수량 차이를 읽나요?",
    direct_terms=r"tableau|태블로|시각화|차트|막대\s*그래프|범주별\s*비교",
)
WORD_ORDER = Unit(
    "english-word-order", "영어 어순", "한국어 문장을 영어의 주어·동사·목적어 순서로 바꾸려면 무엇부터 찾을까?",
    "단순한 타동사 문장을 영어로 옮기고 주어·동사·목적어의 역할과 순서를 설명한다.",
    r"영어|영문|english", r"어순|문장\s*순서|주어.{0,8}동사.{0,8}목적어|\bSVO\b",
    ("원문의 인물·행동·대상이 보존된 영어 문장을 쓴다.", "영어 문장의 주어·동사·목적어를 각각 짚는다.",
     "이 예문에서 한국어와 영어의 동사·목적어 위치 차이를 설명한다."),
    ("‘나는 사과를 좋아한다’를 영어 한 문장으로 옮겨 보세요. 영어 문장에서 주어·동사·목적어를 짚고 두 언어의 순서를 비교해 주세요.",
     "‘우리는 책을 읽는다’를 영어 한 문장으로 옮겨 보세요. 각 성분과 동사·목적어의 위치를 한국어 문장과 비교해 주세요."),
    "영어로 한 문장을 쓰고 세 성분의 순서 표시하기", "주어를 바꾼 새 문장으로 같은 순서 확인하기",
    "누가, 무엇을 하나, 그 행동의 대상이 무엇인가를 따로 적으세요. 영어 문장에서 행동을 어디에 놓아야 할까요?",
    "세 낱말 카드를 ‘사람 | 행동 | 대상’ 자리에 놓은 뒤 한국어 문장과 다른 위치 한 곳을 표시해 보세요.",
    "쓴 문장에서 주어·동사·목적어를 각각 짚고, 동사와 목적어 중 어느 쪽이 먼저 오는지 보충해 주세요.",
    direct_terms=r"영어|영문|english|어순|주어.{0,6}동사.{0,6}목적어|\bSVO\b",
)
STOCK_SUBJECT = r"주식(?!\s*회사)|(?<![가-힣])주가|종가|증시|증권\s*시장|\bstocks?\b|\bshare prices?\b"
STOCK_INTRO = re.compile(rf"({STOCK_SUBJECT})\s*(?:시장\s*)?(입문|기초|공부|학습|분석)", re.I)
PRICE_DATA = Unit(
    "stock-price-data", "거래일별 주가 데이터 정리", "수익률을 구하기 전에 날짜와 가격표를 어떻게 점검할까?",
    "한 종목의 종가를 거래일 순서로 정리하고, 중복·누락이 일간 수익률에 주는 영향을 설명한다.",
    STOCK_SUBJECT, r"데이[터타]|자료|시계열|거래일|중복|누락|결측|전처리|data|time.series",
    ("거래일 순으로 정리하고 값이 같은 중복 행을 찾아 한 행만 남긴다.",
     "가격이 빠진 거래일을 명시하고 그 가격을 미확인 값으로 표시한다.",
     "빠진 가격 때문에 계산할 수 없는 일간 수익률 구간을 설명한다."),
    ("한 종목이 월·화·수 모두 거래됐습니다. 입력한 종가는 ‘수 102, 월 100, 수 102’입니다. "
     "날짜순 표를 적고, 중복·누락을 어떻게 처리했으며 어느 일간 수익률을 구할 수 없는지 설명해 보세요.",
     "한 종목의 연속 거래일이 목·금·다음 월입니다. 종가 기록은 ‘다음 월 55, 목 50, 목 50’입니다. "
     "거래일순 표를 만들고 중복·누락 처리와 계산할 수 없는 일간 수익률 구간을 적어 보세요."),
    "거래일별로 종가 한 칸씩 채우고 원본과 대조하기", "계산 가능한 기간과 확인이 필요한 기간 구분하기",
    "원래 과제에 나온 거래일마다 한 줄씩 만들고 같은 날짜와 가격이 반복된 곳에 표시해 보세요.",
    "거래일을 순서대로 적고 각 칸에 원본에서 확인한 가격만 넣어 보세요.",
    "정리한 표에서 값이 비어 있는 날과 그 앞뒤의 일간 변화율을 계산할 수 있는지 보충해 주세요.",
    preparation="날짜·종목·종가 세 열로 표를 만드세요. 거래일 순으로 정렬하고 같은 종목·날짜의 중복과 빠진 거래일을 확인하면 일간 변화율을 계산할 수 있는 구간이 보입니다.",
)
PRICE_RETURNS = Unit(
    "stock-price-returns", "주가 수익률의 기초 수학", "매일 기준 가격이 달라질 때 전체 기간의 가격 수익률은 어떻게 구할까?",
    "연속한 세 종가에서 일별·전체 가격 수익률을 구하고 기준 가격이 변하는 이유를 설명한다.",
    STOCK_SUBJECT, r"수학|통계|수익률|수익율|변화율|등락률|백분율|복리|mathematics|math\b|returns?\b",
    ("두 구간의 일별 가격 수익률을 부호와 함께 각각 계산한다.",
     "첫 가격과 끝 가격을 사용하거나 기간별 배율을 곱해 전체 가격 수익률을 구한다.",
     "둘째 구간의 기준 가격이 바뀌므로 일별 퍼센트를 단순 합산할 수 없는 이유를 설명한다."),
    ("배당·분할·수수료가 없는 가상 주식의 연속 세 종가가 100원, 110원, 99원입니다. "
     "두 일별 가격 수익률과 전체 가격 수익률을 구하고 왜 일별 퍼센트를 그대로 더할 수 없는지 설명해 보세요.",
     "배당·분할·수수료가 없는 다른 가상 주식의 연속 세 종가는 200원, 160원, 200원입니다. "
     "두 일별 가격 수익률과 전체 가격 수익률을 구하고, 각 변화율의 기준 가격을 들어 결과를 설명해 보세요."),
    "종가 세 개로 구간별 기준 가격과 퍼센트 변화 기록하기", "일별 배율의 곱을 처음과 끝의 가격비와 대조하기",
    "각 구간에서 끝 가격에서 시작 가격을 빼고 그 구간의 시작 가격으로 나눠 보세요. 전체 기간에도 같은 식을 적용하세요.",
    "세 가격 밑에 화살표 두 개를 그려 각 화살표가 출발한 가격을 분모에 적어 보세요.",
    "두 일별 변화율과 전체 변화율을 구분하고, 둘째 날의 분모가 무엇인지 설명을 보충해 주세요.",
    preparation="먼저 분수와 백분율을 익히세요. 하루의 가격 수익률(%)은 (오늘 종가 − 직전 거래일 종가) ÷ 직전 거래일 종가 × 100입니다. 이어서 일별 배율을 곱해 전체 변화를 계산하세요. 이 연습을 마치면 일별 수익률의 평균과 표준편차를 공부할 수 있습니다.",
)
EXPLORATION = Unit(
    "question-exploration", "내 질문의 탐색 계획", "이 질문을 공부한 뒤 무엇을 보여 줄 수 있으면 좋을까?",
    "원래 질문을 유지하고, 만들 결과물 하나와 스스로 확인할 기준을 정해 첫 시도를 기록한다.",
    r"학습\s*질문", r"탐색\s*계획",
    ("원래 질문과 관련해 알아보거나 시도한 대상을 하나 명시한다.", "작성했거나 작성하려는 결과물의 형태와 내용을 구체적으로 적는다.",
     "결과물을 보고 달성 여부를 확인할 방법을 적는다."),
    ("원래 질문에서 가장 궁금한 점 하나를 고르세요. 첫 시도로 만들 결과물과 그것을 보고 무엇을 확인할지 적어 주세요.",
     "첫 시도에서 실제로 만든 결과물과 확인한 내용을 적어 주세요. 다음 시도에서는 무엇을 확인하면 좋을까요?"),
    "궁금한 점 하나와 결과물·확인 방법 기록하기", "확인 기준을 적용해 첫 시도에서 알게 된 점 적기",
    "지금 궁금한 것 하나에 밑줄을 긋고, 그것을 확인할 결과물 한 가지를 적어 보세요.",
    "‘나는 ___을 알아보고, ___을 만들고, ___을 보고 확인한다’의 빈칸을 채워 보세요.",
    "관심 대상, 결과물, 확인 방법 중 아직 적지 않은 부분을 보충해 주세요.",
    second_rubric=("원래 질문을 두고 실제로 한 시도와 만든 결과물을 적는다.",
                   "그 결과물에서 무엇을 확인했는지 관찰한 내용을 적는다.",
                   "다음에 무엇을 점검할지 구체적인 기준을 정한다."),
)
SUBJECT_UNITS = (ORDERS, CHARTS, WORD_ORDER, PRICE_DATA, PRICE_RETURNS)
UNITS = {unit.key: unit for unit in (*SUBJECT_UNITS, EXPLORATION)}
TABLES = [{"A": [2, 4, 6], "B": [9]}, {"A": [8, 6], "B": [2, 3, 4, 3]}]


def option_for(unit, terms):
    return {"unit": unit.key, "title": unit.title, "question": unit.question, "matched": terms,
            "goal": unit.goal, "first_task": unit.prompts[0], "rubric": list(unit.rubric),
            **({"preparation": unit.preparation} if unit.preparation else {}),
            **({"orders": TABLES[0]} if unit == ORDERS else {})}


def question_options(text):
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 500:
        raise ValueError("학습 질문을 1~500자로 입력해 주세요.")
    question = text.strip()
    options = []
    for unit in SUBJECT_UNITS:
        if terms := unit.question_terms(question):
            options.append(option_for(unit, terms))
    if not any(o["unit"] in (PRICE_DATA.key, PRICE_RETURNS.key) for o in options):
        intro = STOCK_INTRO.search(question)
        if intro:
            options.extend(option_for(unit, list(intro.groups())) for unit in (PRICE_DATA, PRICE_RETURNS))
    result = {"question": question, "options": options, "topics": [u.title for u in SUBJECT_UNITS]}
    if not options:
        result["exploration"] = option_for(EXPLORATION, [])
    return result


def single_question_unit(preview):
    """Keep the CLI shortcut for a single question that names a supported exercise."""
    if "exploration" in preview:
        raise ValueError(f"이 주제의 전용 과제는 아직 없습니다. 같은 질문으로 탐색 계획을 세우려면 --unit {EXPLORATION.key}를 선택하세요.")
    if len(preview["options"]) == 1:
        unit = UNITS[preview["options"][0]["unit"]]
        question = preview["question"]
        if unit.matches(question) and (unit != CHARTS or re.search(r"항목별|범주별|막대|수량.{0,6}비교|필드.{0,5}배치", question)):
            return unit
    raise ValueError("question-options로 제공되는 목표를 확인한 뒤 --unit으로 선택해 주세요. 지원 단원: "
                     + ", ".join(preview["topics"]))
