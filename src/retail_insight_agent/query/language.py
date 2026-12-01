"""Shared RetailInsight vocabulary and bounded query-language helpers."""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta

from .models import DimensionFilter, QueryPlan, SortOrder, TimeRange

DIGITS = "零一二三四五六七八九"
NUM = r"[0-9]+|[零一二三四五六七八九十百两]+"
DATE = re.compile(
    rf"(?:(?P<year>[0-9]{{4}})年)?(?P<month>{NUM})月(?:份)?(?:(?P<day>{NUM})[日号])?"
)
ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
CALENDAR_PERIOD = re.compile(
    r"(?<![0-9])(?:(?:(?P<year>[0-9]{4})年?)?"
    r"(?:(?:第)?(?P<quarter>[1-4一二三四])季度?|q(?P<q>[1-4])|(?P<half>[上下])半年)"
    r"|(?P<whole_year>[0-9]{4})年(?:全年|整年)?(?![初底末])(?:度)?)"
)
DAY_TAIL = re.compile(rf"(?:和|、|至|到)(?P<day>{NUM})[日号]")
RANGE_JOIN = re.compile(r"(?:到|至|—|-)")
EACH_PREFIX = r"(?:各(?:个(?:不同的?)?)?|每(?:一)?(?:个|种|位)?|不同的?|逐(?:个|类)?)"
MONTHLY = re.compile(rf"月度趋势|按月|{EACH_PREFIX}月(?:份)?")
ALL_YEARS = re.compile(r"所有年份|全部年份|全量年份|历年|全历史")
ITEM_BREAKDOWN = re.compile(
    r"(?:各(?:个|种)?|每(?:一)?(?:个|种|款)|逐个)商品(?!类目|类别|分类)"
    r"|按(?:照)?商品(?!类目|类别|分类|金额|价格|销售收入|销售额|商品)"
    r"|(?:按)?(?:单品|商品(?:编号|id))(?![a-z0-9])"
    r"|(?:销售额|销量|卖得)(?:最高|最好|最多)的(?:那?[款个])?商品(?!类目|类别|分类)"
    r"|哪(?:一)?款商品(?!类目|类别|分类)"
)
ITEM_GRAIN_HINT = "当前查询支持按商品类目汇总，暂不支持按单品编号拆分。若要看类目销售额，请回复「按商品类目」。"
YEAR_BREAKDOWN = re.compile(
    rf"{EACH_PREFIX}年(?:份|度)?|哪一年|按年|年度趋势|(?:所有|全部)年份.{{0,14}}(?:变化|趋势)"
)
MONTH_EXTREME = re.compile(r"哪个月份|哪一个月|哪月")
ANNUAL_VOLATILITY = re.compile(r"(?:所有年份|全历史|历年).{0,16}波动最大.{0,10}州")
NO_GROUP = re.compile(
    r"(?:不要|无需|不用|不必)(?:再)?按(?:商品)?(?:类目|类别|分类|州|卖家)(?:分别)?(?:统计|分组|拆分)?"
    r"|(?:不分组|不拆分|无需拆分|只(?:要|看)(?:总额|总量|合计))"
)
CATEGORY_FAMILIES = {
    "电子产品": ("electronics",),
    "家具类": (
        "furniture_bedroom",
        "furniture_decor",
        "furniture_living_room",
        "furniture_mattress_and_upholstery",
        "kitchen_dining_laundry_garden_furniture",
        "office_furniture",
    ),
}
THRESHOLD = re.compile(
    r"(?<!不)(?<!未)(?:超过|大于)(?P<value>[0-9]+(?:,[0-9]{3})*(?:\.[0-9]{1,2})?)(?![0-9,.])(?:brl|雷亚尔)?"
)
THRESHOLD_TERM = re.compile(r"超过|大于|低于|少于|至少|不低于")
CONCENTRATION = re.compile(
    r"(?:占|贡献了).{0,14}(?:比例|百分比)|主要(?:来自|来源|收入来源)|构成"
)
TOP = re.compile(
    rf"(?:前|倒数|top|最(?:高|低|多|少)的|取最(?:高|低|多|少))(?P<n>{NUM})(?:个|笔|名|组|位)?"
)
ASC = re.compile(r"倒数|最低|最少|升序|从低到高")
RANK = re.compile(r"最高|最低|最多|最少|最好|排名|排行|降序|升序|从高到低|从低到高")
SINGLE = re.compile(r"哪(?:一)?个|哪位|谁")
STATES = frozenset(
    [
        "AC",
        "AL",
        "AP",
        "AM",
        "BA",
        "CE",
        "DF",
        "ES",
        "GO",
        "MA",
        "MT",
        "MS",
        "MG",
        "PA",
        "PB",
        "PR",
        "PE",
        "PI",
        "RJ",
        "RN",
        "RS",
        "RO",
        "RR",
        "SC",
        "SP",
        "SE",
        "TO",
    ]
)
STATE = re.compile(r"(?<![a-z0-9])[a-z]{2}(?![a-z0-9])")
STATE_REPLACE = re.compile(
    r"(?:把|将|从)(?P<old>[a-z]{2})州?(?:换成|改成|改为|替换为|变成)(?P<new>[a-z]{2})州?"
)
SELLER = re.compile(r"(?<![a-z0-9])[a-f0-9]{32}(?![a-z0-9])")
CATEGORY_CODE = re.compile(r"类目(?:名|代码)(?:为|是|叫)?([a-z][a-z0-9_]*)")
CATEGORY_PREFIX_CODE = re.compile(
    r"(?<![a-z0-9_])([a-z][a-z0-9_]*_[a-z0-9_]+|furniture|toys|audio|auto|baby|food|drinks|flowers|music|art|perfumery|stationery)(?:商品)?(?:类目|品类|类别)"
)
RELATIVE_TIME = re.compile(
    r"今年|去年|明年|上个?月|下个?月|本月|最近|近[一二三四五六七八九十0-9]+天"
)
EXCLUSION = re.compile(r"排除|不算|剔除|不含|除去|除了")
DIMENSIONS = {
    "买家州": "customer_state",
    "客户州": "customer_state",
    "卖家州": "seller_state",
    "发货州": "seller_state",
    "州别": "customer_state",
    "州": "customer_state",
    "商品类目": "product_category",
    "商品类别": "product_category",
    "商品分类": "product_category",
    "商品品类": "product_category",
    "类目": "product_category",
    "类别": "product_category",
    "品类": "product_category",
    "卖家": "seller_id",
}
DIMENSION = "|".join(sorted(DIMENSIONS, key=len, reverse=True))
DIMENSION_SPEC = rf"(?:{EACH_PREFIX})?(?:{DIMENSION})"
DIMENSION_LIST = rf"{DIMENSION_SPEC}(?:(?:[、，,/]|和|及|与){DIMENSION_SPEC})*"
GROUP = re.compile(
    rf"按(?:照)?(?P<dims>{DIMENSION_LIST})|(?:把|将)(?P<cross>{DIMENSION_LIST})交叉"
    rf"|以(?P<by>{DIMENSION_LIST})(?:为单位|为维度|分组)"
    rf"|(?P<by_prefix>{DIMENSION_LIST})(?:分别|各自)"
)
EACH = re.compile(rf"{EACH_PREFIX}(?P<dim>{DIMENSION})|分(?P<by_dim>{DIMENSION})")
DIMENSION_TERM = re.compile(DIMENSION)
BREAKDOWN_INTENT = re.compile(
    rf"分组|拆分|分别|各自|逐项|{EACH_PREFIX}[^,，。]{{1,10}}(?:销售额|订单数|客单价)"
)
UNSUPPORTED_BREAKDOWN = re.compile(
    rf"(?:按(?:照)?(?:{DIMENSION_LIST}(?:和|及|与|、))?|{EACH_PREFIX})"
    r"(?:销售)?(?:渠道|门店|店铺|仓库|物流商|商品名称)"
)
GROUP_CLARIFICATION = "请明确要按哪个维度拆分，例如买家州、商品类目或卖家。"
ORDERS = "completed_order_count"
SALES = "item_sales_amount"
AOV = "item_sales_aov"

# Display vocabulary for source translation values. Query filters use the Olist codes.
CATEGORY_ALIASES = {
    "床品桌浴": "bed_bath_table",
    "电话通讯": "telephony",
    "电话通信": "telephony",
    "健康美容": "health_beauty",
    "美妆个护": "health_beauty",
    "电脑配件": "computers_accessories",
    "计算机配件": "computers_accessories",
    "手表礼品": "watches_gifts",
    "家居用品": "housewares",
    "运动休闲": "sports_leisure",
    "家具装饰": "furniture_decor",
    "汽车用品": "auto",
    "母婴用品": "baby",
    "婴儿用品": "baby",
    "宠物用品": "pet_shop",
    "园艺工具": "garden_tools",
    "冷气空调": "air_conditioning",
    "办公家具": "office_furniture",
    "卧室家具": "furniture_bedroom",
    "客厅家具": "furniture_living_room",
    "床垫软垫": "furniture_mattress_and_upholstery",
    "厨房餐厅家具": "kitchen_dining_laundry_garden_furniture",
    "行李箱包": "luggage_accessories",
    "时尚箱包": "fashion_bags_accessories",
    "时尚女装": "fashio_female_clothing",
    "女装": "fashio_female_clothing",
    "时尚男装": "fashion_male_clothing",
    "男装": "fashion_male_clothing",
    "童装": "fashion_childrens_clothes",
    "时尚鞋靴": "fashion_shoes",
    "运动服饰": "fashion_sport",
    "内衣泳装": "fashion_underwear_beach",
    "文具": "stationery",
    "乐器": "musical_instruments",
    "家用电器": "home_appliances",
    "小家电": "small_appliances",
    "固定电话": "fixed_telephony",
    "食品饮料": "food_drink",
    "食品": "food",
    "饮料": "drinks",
    "鲜花": "flowers",
    "尿布卫生": "diapers_and_hygiene",
    "普通图书": "books_general_interest",
    "进口图书": "books_imported",
    "技术图书": "books_technical",
    "圣诞用品": "christmas_supplies",
    "派对用品": "party_supplies",
    "香水": "perfumery",
    "酷玩好物": "cool_stuff",
    "摄影器材": "cine_photo",
    "电脑整机": "computers",
    "游戏主机": "consoles_games",
    "平板打印": "tablets_printing_image",
    "建材工具": "construction_tools_construction",
    "照明工具": "construction_tools_lights",
    "安防工具": "construction_tools_safety",
    "五金工具": "costruction_tools_tools",
    "花园工具": "costruction_tools_garden",
    "家居舒适": "home_comfort_2",
    "家装建材": "home_construction",
    "工商业设备": "industry_commerce_and_business",
    "农工商": "agro_industry_and_commerce",
    "安防服务": "security_and_services",
    "安防标识": "signaling_and_security",
    "艺术品": "art",
    "手工艺品": "arts_and_craftmanship",
    "音频设备": "audio",
    "音乐cd": "cds_dvds_musicals",
    "影音光盘": "dvds_blu_ray",
    "玩具": "toys",
    "集市商品": "market_place",
    "厨房用品": "la_cuisine",
    "咖啡机烤箱小家电": "small_appliances_home_oven_and_coffee",
}
EXTRA_ALIASES = {
    SALES: (
        "卖了多少钱",
        "卖多少钱",
        "销售金额",
        "销售总额",
        "销售变动",
        "销售变化",
        "卖得最好",
        "卖得最多",
        "最畅销",
        "成交额",
        "营业额",
        "营收",
        "销售收入",
    ),
    ORDERS: ("已送达订单", "订单量", "订单数量", "订单总数", "订单数", "送达订单", "下单量"),
    AOV: ("平均每单的商品金额",),
    "freight_amount": ("运费",),
    "gross_gmv": ("含运费卖了多少钱", "含运费营收", "含运费总金额"),
    "sold_item_count": (
        "卖了多少件",
        "卖出多少件",
        "售出多少件",
        "多少件商品",
        "销量是多少",
        "销量",
        "售出件数",
        "销售商品数",
    ),
    "canceled_order_count": ("取消了多少单", "取消多少单", "取消订单", "退单量"),
}
UNSUPPORTED = (
    (
        r"注册(?:客户|用户|人数|买家)|(?:会员|账户)总数",
        "Olist 没有注册账户或会员数据。可以查询有已送达订单的去重买家数。",
    ),
    (r"支付方式|付款方式|实付|支付gmv", "付款方式 / 实付金额未纳入当前数据契约。"),
    (r"净利率|利润|毛利|成本", "当前数仓缺少成本与净收入口径，无法计算利润。"),
    (r"库存|周转", "当前数仓没有库存数据。"),
    (r"评分|评价|评论", "评论和评分未纳入当前查询范围。"),
    (r"送达时效|耗时|几天送达|配送时长", "当前数仓没有计算送达时效所需的字段。"),
    (
        r"城市|按国家|品牌|sku",
        "该维度不在可查询范围。可使用买家州、卖家州、商品类目或卖家。",
    ),
    (
        r"每天|逐日|按日|逐月|按月|趋势|折线|预测",
        "当前入口不支持日期分组、趋势图或预测。",
    ),
)
MULTI = re.compile(
    r"对比|相比|比.+(?:多少|怎么样|多了|少了)|(?:跟|和|与).+比|差了多少|基期|贡献|变化|变动|抵消|为什么.+(?:上升|下降)|变化率|增幅|降幅|导出|报告|excel|pdf"
)
KNOWLEDGE = re.compile(
    r"口径|怎么(?:算|去重|计算)|如何(?:算|去重|计算)|按什么去重|包含运费吗|含运费吗"
)
RESTRICT = re.compile(
    r"只看|只要(?:看)?(?!前)|仅(?:看|限)|不算|排除|剔除|除了|除去|筛选"
)


@dataclass(frozen=True)
class Decision:
    plan: QueryPlan | None = None
    metric_definition: str | None = None
    message: str | None = None
    missing_time: bool = False


class MissingQueryTime(ValueError):
    """A user must supply a period or its missing year."""


class MissingQueryGrouping(ValueError):
    """A requested breakdown could not be mapped to a dimension."""


def normalize(message):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", message)).casefold()


def unsupported_hint(message):
    monthly = monthly_range(message)
    return next(
        (
            hint
            for pattern, hint in UNSUPPORTED
            if re.search(pattern, message)
            and not (
                monthly
                and "日期分组" in hint
                and not re.search(r"每天|逐日|按日|预测", message)
            )
        ),
        None,
    )


def _number(token):
    if token.isascii():
        return int(token)
    token = token.replace("两", "二")
    for unit, scale in (("百", 100), ("十", 10)):
        if unit in token:
            before, after = token.split(unit, 1)
            return (DIGITS.index(before) if before else 1) * scale + (
                _number(after) if after else 0
            )
    return DIGITS.index(token)


def _next_month(day):
    return date(day.year + (day.month == 12), day.month % 12 + 1, 1)


def named_periods(message):
    months = [item.span() for item in DATE.finditer(message)]
    return [
        item
        for item in CALENDAR_PERIOD.finditer(message)
        if not any(item.start() < end and start < item.end() for start, end in months)
    ]


def monthly_range(message):
    return bool(
        MONTHLY.search(message)
        and (
            named_periods(message)
            or len(list(DATE.finditer(message))) == 2
            and RANGE_JOIN.search(message)
        )
    )


def _calendar_ranges(tokens, default_year=None):
    year = default_year
    result = []
    for token in tokens:
        fields = token.groupdict()
        if supplied := fields.get("whole_year") or fields.get("year"):
            year = int(supplied)
        if year is None:
            raise ValueError("请为查询期间注明年份。")
        if month := fields.get("month"):
            start = date(
                year, _number(month), _number(fields["day"]) if fields["day"] else 1
            )
            end = start + timedelta(days=1) if fields["day"] else _next_month(start)
        else:
            quarter = fields.get("quarter") or fields.get("q")
            first = (
                1 + 3 * (_number(quarter) - 1)
                if quarter
                else 7
                if fields.get("half") == "下"
                else 1
            )
            count = 3 if quarter else 6 if fields.get("half") else 12
            following = first + count - 1
            start = date(year, first, 1)
            end = date(year + following // 12, following % 12 + 1, 1)
        result.append(TimeRange(start=start, end=end))
    return result


def replace_period_year(period, year):
    return TimeRange(
        start=period.start.replace(year=year),
        end=period.end.replace(year=year + period.end.year - period.start.year),
    )


def period_override(message, previous):
    tokens = sorted(
        [*DATE.finditer(message), *named_periods(message)],
        key=lambda item: item.start(),
    )
    if len(tokens) == 1 and re.fullmatch(r"[0-9]{4}年", tokens[0][0]):
        return replace_period_year(previous, int(tokens[0][0][:4]))
    if (
        tokens
        and not any(tokens[0].groupdict().get(key) for key in ("year", "whole_year"))
        and not ISO_DATE.search(message)
    ):
        start = tokens[0].start()
        message = f"{message[:start]}{previous.start.year}年{message[start:]}"
    return _time(message)


def _time(message):
    if RELATIVE_TIME.search(message):
        raise ValueError(
            "当前数仓覆盖 2016-09-15 至 2018-08-29 的历史订单，不支持相对时间，请注明具体年份和月份（如 2018 年 7 月）。"
        )
    if re.search(r"(?:到|至)同一(?:个)?时刻", message):
        raise ValueError("开始日期必须早于结束日期。")
    if re.search(r"(?:[年月季日号]|[0-9])(?:之前|之后|以前|以后|以来)", message):
        raise ValueError("请指定明确的开始和结束日期。")
    iso = list(ISO_DATE.finditer(message))
    if iso:
        if len(iso) == 1:
            if RANGE_JOIN.search(message[iso[0].end() :]) or DATE.search(message):
                raise ValueError("请明确开始日期和结束日期。")
            start = date.fromisoformat(iso[0][0])
            return TimeRange(start=start, end=start + timedelta(days=1))
        if len(iso) != 2 or not RANGE_JOIN.search(
            message[iso[0].end() : iso[1].start()]
        ):
            raise ValueError("请明确开始日期和结束日期。")
        start, end = (date.fromisoformat(item[0]) for item in iso)
        if start >= end:
            raise ValueError("开始日期必须早于结束日期。")
        return TimeRange(start=start, end=end)

    matches = list(DATE.finditer(message))
    if named := named_periods(message):
        tokens = sorted([*named, *matches], key=lambda token: token.start())
        periods = _calendar_ranges(tokens)
        if len(periods) == 1:
            return periods[0]
        if len(periods) != 2 or not RANGE_JOIN.fullmatch(
            message[tokens[0].end() : tokens[1].start()]
        ):
            raise ValueError("请用“至”连接一个连续范围的起止期间。")
        start, end = periods[0].start, periods[1].end
        if start >= end:
            raise ValueError("开始日期必须早于结束日期。")
        return TimeRange(start=start, end=end)
    if not matches:
        raise MissingQueryTime("请提供查询时间，例如年份和月份。")
    if not matches[0]["year"]:
        raise MissingQueryTime("请问是哪一年的数据？")
    first, *rest = matches
    year = int(first["year"])
    start = date(
        year, _number(first["month"]), _number(first["day"]) if first["day"] else 1
    )
    if len(rest) > 1:
        raise ValueError("请提供一个连续的查询时间范围。")
    if rest:
        [last] = rest
        if not RANGE_JOIN.search(message[first.end() : last.start()]):
            raise ValueError("请明确开始日期和结束日期。")
        finish = date(
            int(last["year"] or year),
            _number(last["month"]),
            _number(last["day"]) if last["day"] else 1,
        )
    else:
        last = first
        finish = start
        tail = DAY_TAIL.match(message[first.end() :])
        if first["day"] and tail:
            finish = date(start.year, start.month, _number(tail["day"]))
            if ("和" in tail[0] or "、" in tail[0]) and finish - start != timedelta(
                days=1
            ):
                raise ValueError("请提供一个连续的查询时间范围。")
    end = finish + timedelta(days=1) if last["day"] else _next_month(finish)
    if finish < start:
        raise ValueError("开始日期必须早于结束日期。")
    return TimeRange(start=start, end=end)


def comparison_periods(message):
    dates = list(DATE.finditer(message))
    iso = list(ISO_DATE.finditer(message))
    dates = sorted([*dates, *named_periods(message)], key=lambda token: token.start())
    if len(iso) == 2 and not dates:
        dates = iso
        periods = [_time(item[0]) for item in dates]
    elif len(dates) == 2 and not iso:
        periods = _calendar_ranges(dates)
    else:
        raise ValueError(
            "请注明多期比较的基期和报告期（年份和月份，也可指定季度或全年）。"
        )
    if periods[0] == periods[1]:
        raise ValueError("请提供两个不同的比较期间。")
    first, second = dates
    connector = message[first.end() : second.start()]
    if re.search(r"跟|相比|比", connector) and "基期" not in connector:
        periods.reverse()
    return periods


def _metric_matches(message, metrics):
    found = set()
    remaining = re.sub(r"已?送达订单(?:的)?(?=(?:商品)?销售)", "", message)
    remaining = re.sub(r"已送达订单(?:中|里)", "", remaining)
    remaining = re.sub(r"(?:包|不)含运费吗?|含运费吗", "", remaining)
    aliases = sorted(
        (
            (normalize(alias), key)
            for key, (metric, _) in metrics.items()
            for alias in (
                metric.display_name,
                *metric.aliases,
                *EXTRA_ALIASES.get(key, ()),
            )
        ),
        key=lambda pair: -len(pair[0]),
    )
    for alias, key in aliases:
        if alias in remaining:
            found.add(key)
            remaining = remaining.replace(alias, "·")
    if (
        ORDERS in metrics
        and not found
        and re.search(r"(?:多少|几)(?:笔|个|单)?订单|(?:下了|有)多少单", message)
    ):
        found.add(ORDERS)
    if (
        not found
        and SALES in metrics
        and re.search(r"类目构成.{0,15}(?:主要)?收入来源", message)
    ):
        found.add(SALES)
    return found


def _groups(message, ranked, both_states):
    selections = sorted(
        [*EACH.finditer(message), *GROUP.finditer(message)],
        key=lambda match: match.start(),
    )
    names = [
        name
        for match in selections
        for name in DIMENSION_TERM.findall(match[match.lastgroup])
    ]
    if "州别" in message and not names:
        names.append("州别")
    if ranked and not names:
        mentions = DIMENSION_TERM.findall(message)
        if mentions:
            names.append(mentions[-1])
    if both_states and BREAKDOWN_INTENT.search(message):
        names.insert(0, "州")
    return list(dict.fromkeys(DIMENSIONS[name] for name in names))


def query_shape(message, metric, multiple_states):
    share = metric == SALES and CONCENTRATION.search(message)
    top = TOP.search(message)
    threshold = THRESHOLD.search(message)
    if THRESHOLD_TERM.search(message) and threshold is None:
        raise ValueError("分组金额阈值支持“超过”加数字，请明确阈值。")
    no_group = NO_GROUP.search(message)
    if UNSUPPORTED_BREAKDOWN.search(message) and not no_group:
        raise ValueError(GROUP_CLARIFICATION)
    ranked = bool(top or RANK.search(message) or share or threshold)
    dimensions = [] if no_group else _groups(message, ranked, multiple_states)
    if not no_group and (monthly_range(message) or MONTH_EXTREME.search(message)):
        if dimensions:
            raise ValueError(
                "月度序列当前仅支持按月份分组，请确认要看月度走势还是按业务维度拆分。"
            )
        dimensions = ["order_month"]
    elif not no_group and ANNUAL_VOLATILITY.search(message):
        return ["order_year", "customer_state"], None, False, None, None
    elif not no_group and YEAR_BREAKDOWN.search(message):
        if dimensions and ranked:
            raise ValueError("请明确要看各年度总额排名，还是指定年份内的分组排名。")
        dimensions = ["order_year", *dimensions]
    if not dimensions and not no_group and BREAKDOWN_INTENT.search(message):
        raise MissingQueryGrouping(GROUP_CLARIFICATION)
    limit = (
        _number(top["n"])
        if top
        else 1
        if ranked
        and (
            SINGLE.search(message)
            or MONTH_EXTREME.search(message)
            or "哪一年" in message
        )
        else None
    )
    return (
        dimensions,
        None if share else limit,
        ranked,
        float(threshold["value"].replace(",", "")) if threshold else None,
        (limit or 3) if share else None,
    )


def _has_unresolved_category_filter(message: str) -> bool:
    if re.search(r"类目(?:名|代码)", message):
        return True
    if re.search(r"(?:只看|仅看|筛选|排除|除了)[^，,。]{0,16}(?:类目|品类|类别)", message):
        return True
    generic_tails = (
        "各",
        "各个",
        "每个",
        "每一个",
        "不同",
        "按",
        "按照",
        "分",
        "什么",
        "哪个",
        "哪一个",
        "哪些",
        "该",
        "这",
        "这个",
        "那个",
        "已知",
        "未知",
        "缺失",
        "所有",
        "全部",
        "前",
        "名",
        "两",
        "三",
        "几",
        "和",
        "与",
        "或",
        "年",
        "月",
        "日",
        "季",
        "度",
        "第",
        "看",
        "查",
        "是",
        "的",
    )
    for match in re.finditer(
        r"(?:^|[，,。]|年|月|日|度|看|查|统计|的)([a-z0-9_\u4e00-\u9fff]{1,18}?)(?:商品)?(?:类目|品类|类别)(?:的|销售额|销售|订单|客单价|买家|卖了|一共|总共|合计)",
        message,
    ):
        prefix = match[1].strip()
        if not prefix or prefix.isdigit():
            continue
        if any(prefix.endswith(tail) for tail in generic_tails):
            continue
        return True
    return False


def _filter_slots(message, *, resolved_categories=None):
    replaced_spans = []
    for match in STATE_REPLACE.finditer(message):
        old_code, new_code = match["old"].upper(), match["new"].upper()
        if old_code not in STATES or new_code not in STATES:
            raise ValueError("请提供有效的巴西买家州缩写。")
        replaced_spans.append(match.span("old"))
    state_tokens = [
        token
        for token in STATE.finditer(message)
        if token[0].upper() in STATES
        and not any(
            start <= token.start() and token.end() <= end
            for start, end in replaced_spans
        )
    ]
    invalid_states = [
        match[0]
        for match in STATE.finditer(message)
        if message[match.end() :].startswith("州") and match[0].upper() not in STATES
    ]
    if invalid_states:
        raise ValueError("请提供有效的巴西买家州缩写。")
    state_values = list(dict.fromkeys(token[0].upper() for token in state_tokens))
    seller_values = (
        list(dict.fromkeys(SELLER.findall(message))) if "卖家" in message else []
    )
    if resolved_categories is not None:
        category = [(message.index(label), code) for label, code in resolved_categories]
    else:
        category = [
            (match.start(), match[1]) for match in CATEGORY_CODE.finditer(message)
        ]
        category.extend(
            (match.start(), match[1])
            for match in CATEGORY_PREFIX_CODE.finditer(message)
        )
        matched_spans = []
        for alias, codes in sorted(
            CATEGORY_FAMILIES.items(), key=lambda item: -len(item[0])
        ):
            if alias in message:
                pos = message.index(alias)
                matched_spans.append((pos, pos + len(alias)))
                category.extend((pos, code) for code in codes)
        for alias, value in sorted(
            CATEGORY_ALIASES.items(), key=lambda item: -len(item[0])
        ):
            pos = message.find(alias)
            if pos >= 0 and not any(
                start <= pos and pos + len(alias) <= end
                for start, end in matched_spans
            ):
                matched_spans.append((pos, pos + len(alias)))
                category.append((pos, value))
        if "unknown" in message or "缺失" in message and "类目" in message:
            category.append(
                (
                    message.index("unknown")
                    if "unknown" in message
                    else message.index("缺失"),
                    "UNKNOWN",
                )
            )
        if "只看已知类目" in message:
            category.append((message.index("已知类目"), "UNKNOWN"))

    state_dim = (
        "seller_state"
        if re.search(r"卖家(?:所在)?州|发货州", message)
        and not re.search(r"买家(?:所在)?州|客户州", message)
        else "customer_state"
    )
    slots = [
        (
            state_dim,
            state_values,
            state_tokens[0].start() if state_tokens else None,
        ),
        (
            "product_category",
            list(dict.fromkeys(value for _, value in category)),
            min((pos for pos, _ in category), default=None),
        ),
        (
            "seller_id",
            seller_values,
            message.index(seller_values[0]) if seller_values else None,
        ),
    ]
    excluded = list(EXCLUSION.finditer(message))
    negative_field = None
    if excluded:
        if len(excluded) > 1:
            raise ValueError("请分别说明要排除的筛选值。")
        targets = [
            (pos, field)
            for field, _, pos in slots
            if pos is not None and pos >= excluded[0].end()
        ]
        if not targets:
            raise ValueError("请明确要排除的州、商品类目或卖家。")
        negative_field = min(targets)[1]
    result = []
    for field, values, _ in slots:
        if not values:
            continue
        negative = (
            field == negative_field
            or field == "product_category"
            and "只看已知类目" in message
        )
        if negative and len(values) != 1:
            raise ValueError("请明确要排除的单个维度值。")
        result.append(
            DimensionFilter(
                field=field,
                operator="ne" if negative else "in" if len(values) > 1 else "eq",
                value=values if len(values) > 1 else values[0],
            )
        )
    return result, len(state_values) > 1


def interpret_query(
    text,
    metrics,
    max_rows,
    *,
    delivery=False,
    dataset_range=None,
    partial_time=False,
    entities=None,
):
    message = normalize(text)
    if re.search(r"另一个窗口|其他会话|跨会话", message):
        return Decision(message="报告只可从原会话授权访问。")
    if hint := unsupported_hint(message):
        return Decision(message=hint)

    matches = _metric_matches(message, metrics)
    if ORDERS in metrics and re.search(
        r"送达(?:了)?(?:多少|几)(?:笔|个)?订单", message
    ):
        matches.add(ORDERS)
    if re.search(r"所有订单|全部订单|未送达", message):
        return Decision(
            message="当前订单数只统计已送达订单。请确认是否采用已送达状态。"
        )
    if (
        not delivery
        and MULTI.search(message)
        and not CONCENTRATION.search(message)
        and not (
            re.search(r"一共|合计|加总", message)
            and not re.search(r"比较|对比|相比|同比", message)
        )
        and not (ALL_YEARS.search(message) and YEAR_BREAKDOWN.search(message))
    ) or len(matches) > 1:
        if re.search(r"对比|相比|(?:跟|和|与).+比", message) and (
            not re.search(r"[0-9]{4}年", message)
            or "上月" in message
            and not DATE.search(message)
        ):
            return Decision(message="请注明比较的年份和两个期间，以确定时间范围。")
        return Decision(
            message="请指定单指标和明确的查询日期。对比需要两个期间，贡献拆解还需要一个维度。"
        )
    if not matches:
        if "地区" in message or re.search(r"最好|最高|最多", message):
            return Decision(
                message="请说明指标及排名对象，例如买家州、商品类目或卖家。"
            )
        return Decision(
            message="请补充要查询的指标和时间范围，例如指定年月的商品销售额。"
        )
    metric_id = next(iter(matches))
    if KNOWLEDGE.search(message):
        return Decision(metric_definition=metric_id)
    if re.search(r"地区|大区", message) and "买家州" not in message:
        return Decision(message="地区指买家州还是卖家所在州？目前支持买家州。")
    dates = None
    try:
        dates = (
            dataset_range
            if dataset_range
            and (
                ALL_YEARS.search(message)
                or (
                    YEAR_BREAKDOWN.search(message)
                    and not named_periods(message)
                    and not DATE.search(message)
                    and not ISO_DATE.search(message)
                )
            )
            else _time(message)
        )
    except (ValueError, OverflowError) as error:
        if not partial_time or not isinstance(error, MissingQueryTime):
            return _invalid_query_value(error)
    try:
        if ITEM_BREAKDOWN.search(message):
            return Decision(message=ITEM_GRAIN_HINT)
        categories = entities.categories(message) if entities is not None else None
        filter_slots, both_states = _filter_slots(
            message, resolved_categories=categories
        )
        if entities is not None:
            for item in filter_slots:
                if item.field == "seller_id":
                    values = (
                        item.value if isinstance(item.value, list) else [item.value]
                    )
                    entities.confirm_sellers(values)
        dimensions, limit, ranked, minimum, share = query_shape(
            message, metric_id, both_states
        )
    except (ValueError, OverflowError) as error:
        return _invalid_query_value(error)

    if limit is not None and not 1 <= limit <= max_rows:
        return Decision(message=f"排名数量须在 1 到 {max_rows} 的查询上限内。")
    if share is not None and not 1 <= share <= 50:
        return Decision(message="占比统计支持前 1 到 50 个分组。")
    if minimum is not None and not 0 <= minimum <= 1e12:
        return Decision(message="请指定有效的指标阈值，最大为一万亿。")
    if (
        ranked or "分别" in message and not NO_GROUP.search(message)
    ) and not dimensions:
        return Decision(message="请确认按买家州、商品类目还是卖家排名或拆分。")
    if (
        _has_unresolved_category_filter(message)
        and "product_category" not in dimensions
        and not any(slot.field == "product_category" for slot in filter_slots)
    ):
        return Decision(message="请提供可识别的商品类目名称或类目代码。")
    if RESTRICT.search(message) and not filter_slots and not TOP.search(message):
        return Decision(message="请说明要筛选的买家州、商品类目或卖家。")
    if (
        "卖家" in message
        and not any(f.field in ("seller_id", "seller_state") for f in filter_slots)
        and "seller_id" not in dimensions
        and "seller_state" not in dimensions
    ):
        return Decision(message="请提供完整卖家编号，或明确按卖家分组。")
    order = []
    if (
        ranked
        and (dimensions != ["order_month"] or MONTH_EXTREME.search(message))
        or EACH.search(message)
        and dimensions in (["customer_state"], ["seller_state"])
    ):
        order.append(
            SortOrder(
                field=metric_id, direction="asc" if ASC.search(message) else "desc"
            )
        )
    return Decision(
        missing_time=dates is None,
        plan=QueryPlan(
            metric_id=metric_id,
            time_range=dates,
            dimensions=dimensions,
            filters=filter_slots,
            order_by=order,
            limit=limit,
            min_metric_exclusive=minimum,
            share_top_n=share,
        ),
    )


def _invalid_query_value(error):
    hint = str(error)
    return Decision(
        message=hint
        if re.search(r"[\u3400-\u9fff]", hint)
        else "请提供有效的年份、月份和日期。"
    )
