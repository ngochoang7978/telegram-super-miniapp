"""20 topics (Nhóm A Mindset first), 200 WHY?/HOW? keywords, 15 suggested titles, and 10 helper keywords."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Tuple


CHANNEL_FORMAT_LABEL = "Talking-head (4–15 phút)"
CHANNEL_NICHE_LABEL = "Khởi nghiệp đàn ông 30–45 tuổi — Thông tư duy (WHY?) trước, Cách làm (HOW?) sau"
SOURCE_PLATFORM_LABEL = "Bilibili (bỏ qua Douyin)"

STAGE_ORDER = ("Thức tỉnh", "Chuẩn bị", "Hành động", "Phát triển")
PRIORITY_ORDER = {
    "Nhóm A - Ưu tiên cao": 1,
    "Nhóm B - Ưu tiên TB": 2,
    "Nhóm C - Bổ trợ": 3,
}

WHY_TYPE = "WHY? (Tư duy)"
HOW_TYPE = "HOW? (Cách làm)"


@dataclass(frozen=True)
class KeywordSeed:
    seq_no: int
    keyword_zh: str
    meaning_vi: str
    question_type: str  # "WHY? (Tư duy)" or "HOW? (Cách làm)"


@dataclass(frozen=True)
class TopicSeed:
    code: str
    sort_order: int
    name_vi: str
    source_set: str
    priority_group: str
    stage: str
    description_vi: str
    target_audience: str
    keywords: List[KeywordSeed]


@dataclass(frozen=True)
class SuggestedTitleSeed:
    seq_no: int
    question_type: str
    question_zh: str
    title_vi: str
    stage: str


@dataclass(frozen=True)
class HelperKeywordSeed:
    seq_no: int
    keyword_zh: str
    meaning_vi: str
    usage_vi: str


def _kws(items: List[Tuple[int, str, str, str]]) -> List[KeywordSeed]:
    return [KeywordSeed(seq_no=s, question_type=qt, keyword_zh=zh, meaning_vi=vi) for s, qt, zh, vi in items]


DEFAULT_TOPICS: List[TopicSeed] = [
    # ── NHÓM A - ƯU TIÊN CAO (8 chủ đề Tư duy & Phát triển bản thân) ──────────
    TopicSeed(
        code="T01",
        sort_order=1,
        name_vi="01. Nghỉ việc hay tiếp tục đi làm",
        source_set="Bộ 1 - Nền tảng",
        priority_group="Nhóm A - Ưu tiên cao",
        stage="Thức tỉnh",
        description_vi="Đánh thức nhận thức giữa làm thuê ổn định và tự làm chủ ở tuổi 30+.",
        target_audience="Đàn ông 30–45 tuổi phân vân giữa làm thuê ổn định và tự làm chủ",
        keywords=_kws([
            (1, WHY_TYPE, "30多岁了，是继续上班还是自己创业？", "Ngoài 30 tuổi rồi, nên tiếp tục đi làm hay tự khởi nghiệp?"),
            (2, WHY_TYPE, "男人过了35岁还要一直打工吗？", "Đàn ông ngoài 35 tuổi còn nên tiếp tục làm thuê mãi không?"),
            (3, WHY_TYPE, "什么时候辞职创业最合适？", "Khi nào nghỉ việc để khởi nghiệp là thích hợp nhất?"),
            (4, WHY_TYPE, "上班和做生意哪个更有前途？", "Đi làm thuê và tự kinh doanh, con đường nào có tương lai hơn?"),
            (5, WHY_TYPE, "有稳定工作还要不要出来创业？", "Đang có công việc ổn định thì có nên ra ngoài khởi nghiệp không?"),
            (6, WHY_TYPE, "裸辞创业的风险有多大？", "Nghỉ việc không có phương án dự phòng để khởi nghiệp rủi ro đến mức nào?"),
            (7, WHY_TYPE, "35岁不想上班了，出路在哪里？", "35 tuổi không muốn đi làm nữa, lối đi nằm ở đâu?"),
            (46, HOW_TYPE, "不想打工了，普通人还能做什么？", "Không muốn làm thuê nữa, người bình thường còn có thể làm gì?"),
            (47, HOW_TYPE, "辞职创业需要准备多少钱？", "Nghỉ việc khởi nghiệp cần chuẩn bị bao nhiêu tiền?"),
            (48, HOW_TYPE, "打工十几年，想自己做生意该怎么开始？", "Đi làm thuê hơn chục năm, muốn tự kinh doanh thì nên bắt đầu thế nào?"),
        ]),
    ),
    TopicSeed(
        code="T02",
        sort_order=2,
        name_vi="02. Khởi nghiệp tuổi 30–45",
        source_set="Bộ 1 - Nền tảng",
        priority_group="Nhóm A - Ưu tiên cao",
        stage="Thức tỉnh",
        description_vi="Phá bỏ rào cản tuổi tác, thay đổi góc nhìn về cơ hội và sai lầm tuổi trung niên.",
        target_audience="Đàn ông 30–45 tuổi lo sợ muộn màng hoặc gặp biến cố nghề nghiệp tuổi trung niên",
        keywords=_kws([
            (8, WHY_TYPE, "35岁创业晚不晚？", "35 tuổi khởi nghiệp có muộn không?"),
            (9, WHY_TYPE, "40岁了还能从零开始创业吗？", "40 tuổi rồi còn có thể khởi nghiệp từ con số 0 không?"),
            (10, WHY_TYPE, "中年男人创业，最大的机会是什么？", "Cơ hội lớn nhất khi đàn ông trung niên khởi nghiệp là gì?"),
            (11, WHY_TYPE, "中年人创业最容易犯哪些错误？", "Người trung niên khởi nghiệp dễ mắc những sai lầm nào?"),
            (12, WHY_TYPE, "人到中年，创业还有机会吗？", "Đến tuổi trung niên, còn cơ hội khởi nghiệp không?"),
            (49, HOW_TYPE, "45岁创业做什么比较好？", "45 tuổi nên khởi nghiệp lĩnh vực gì?"),
            (50, HOW_TYPE, "35岁以后如何重新规划事业？", "Sau 35 tuổi nên hoạch định lại sự nghiệp thế nào?"),
            (51, HOW_TYPE, "中年失业后，自己做点什么生意好？", "Trung niên thất nghiệp rồi, tự làm kinh doanh gì thì tốt?"),
            (52, HOW_TYPE, "40岁重新开始，应该先做什么？", "40 tuổi bắt đầu lại, nên làm việc gì trước tiên?"),
            (53, HOW_TYPE, "中年创业如何平衡家庭和事业？", "Khởi nghiệp tuổi trung niên cân bằng gia đình và sự nghiệp thế nào?"),
        ]),
    ),
    TopicSeed(
        code="T07",
        sort_order=3,
        name_vi="07. Gia đình, áp lực và tâm lý tuổi trung niên",
        source_set="Bộ 1 - Nền tảng",
        priority_group="Nhóm A - Ưu tiên cao",
        stage="Thức tỉnh",
        description_vi="Chạm sâu vào áp lực cơm áo, gia đình phản đối và rèn bản lĩnh vượt nỗi sợ.",
        target_audience="Đàn ông 30–45 tuổi gánh vác gia đình, cha mẹ già, con nhỏ",
        keywords=_kws([
            (13, WHY_TYPE, "上有老下有小，适合创业吗？", "Trên có cha mẹ già, dưới có con nhỏ, có phù hợp khởi nghiệp không?"),
            (14, WHY_TYPE, "男人到了中年，最大的压力是什么？", "Đàn ông đến tuổi trung niên, áp lực lớn nhất là gì?"),
            (15, WHY_TYPE, "中年男人如何面对失业和收入下降？", "Đàn ông trung niên đối mặt với thất nghiệp và thu nhập giảm sút thế nào?"),
            (16, WHY_TYPE, "害怕创业失败，不敢迈出第一步怎么办？", "Sợ khởi nghiệp thất bại, không dám bước bước đầu tiên thì phải làm sao?"),
            (17, WHY_TYPE, "35岁以后如何摆脱职业焦虑？", "Sau 35 tuổi làm sao thoát khỏi nỗi lo nghề nghiệp?"),
            (18, WHY_TYPE, "为了孩子和家庭，男人应该创业吗？", "Vì con cái và gia đình, đàn ông có nên khởi nghiệp không?"),
            (19, WHY_TYPE, "没有退路的中年人该如何选择？", "Người trung niên không còn đường lui nên lựa chọn thế nào?"),
            (54, HOW_TYPE, "创业和养家糊口怎么兼顾？", "Làm sao vừa khởi nghiệp vừa lo kinh tế gia đình?"),
            (55, HOW_TYPE, "家里人反对创业，我该怎么办？", "Người nhà phản đối khởi nghiệp, tôi nên làm gì?"),
            (56, HOW_TYPE, "如何在压力下保持行动力？", "Làm sao giữ được khả năng hành động khi chịu áp lực?"),
        ]),
    ),
    TopicSeed(
        code="T08",
        sort_order=4,
        name_vi="08. Tư duy, kỹ năng và phát triển bản thân",
        source_set="Bộ 1 - Nền tảng",
        priority_group="Nhóm A - Ưu tiên cao",
        stage="Phát triển",
        description_vi="Nâng cấp tư duy kinh doanh, logic kiếm tiền, kỷ luật và chuyển dịch từ tư duy làm thuê sang làm chủ.",
        target_audience="Người chuyển dịch từ tư duy làm thuê sang tư duy làm chủ",
        keywords=_kws([
            (20, WHY_TYPE, "做生意需要具备哪些能力？", "Kinh doanh cần có những năng lực nào?"),
            (21, WHY_TYPE, "赚钱的底层逻辑是什么？", "Logic nền tảng của việc kiếm tiền là gì?"),
            (22, WHY_TYPE, "人到中年还应该学习什么技能？", "Đến tuổi trung niên vẫn nên học những kỹ năng gì?"),
            (23, WHY_TYPE, "如何从打工思维转变为老板思维？", "Làm sao chuyển từ tư duy làm thuê sang tư duy làm chủ?"),
            (24, WHY_TYPE, "成功创业者有哪些共同特征？", "Những người khởi nghiệp thành công có đặc điểm chung nào?"),
            (57, HOW_TYPE, "普通人如何提升商业思维？", "Người bình thường nâng cao tư duy kinh doanh thế nào?"),
            (58, HOW_TYPE, "如何提高自己的判断力和决策力？", "Làm sao nâng cao khả năng phán đoán và ra quyết định?"),
            (59, HOW_TYPE, "创业者每天应该做什么？", "Người khởi nghiệp nên làm gì mỗi ngày?"),
            (60, HOW_TYPE, "不会管理不会销售，怎么当老板？", "Không biết quản lý, không biết bán hàng thì làm chủ thế nào?"),
            (61, HOW_TYPE, "如何培养执行力和自律能力？", "Làm sao rèn luyện năng lực thực thi và tính kỷ luật?"),
        ]),
    ),
    TopicSeed(
        code="T09",
        sort_order=5,
        name_vi="09. Xây dựng sự nghiệp riêng và mục tiêu tài chính",
        source_set="Bộ 1 - Nền tảng",
        priority_group="Nhóm A - Ưu tiên cao",
        stage="Phát triển",
        description_vi="Định vị mục tiêu tài chính, chuyển từ lương tháng sang thu nhập kinh doanh và hoạch định nửa sau cuộc đời.",
        target_audience="Đàn ông 35–45 tuổi muốn xây sự nghiệp bền vững và nguồn thu độc lập",
        keywords=_kws([
            (25, WHY_TYPE, "创业几年才能稳定下来？", "Khởi nghiệp bao nhiêu năm mới có thể ổn định?"),
            (26, WHY_TYPE, "40岁以后怎样规划自己的后半生？", "Sau 40 tuổi nên hoạch định nửa đời còn lại thế nào?"),
            (27, WHY_TYPE, "人生下半场，应该打工还是做自己的事业？", "Nửa sau cuộc đời nên làm thuê hay xây dựng sự nghiệp riêng?"),
            (62, HOW_TYPE, "怎样建立一份属于自己的事业？", "Làm thế nào xây dựng sự nghiệp thuộc về chính mình?"),
            (63, HOW_TYPE, "普通人如何实现财务自由？", "Người bình thường làm sao đạt được tự do tài chính?"),
            (64, HOW_TYPE, "如何从月薪变成经营收入？", "Làm sao chuyển từ lương tháng sang thu nhập kinh doanh?"),
            (65, HOW_TYPE, "怎样打造不依赖打工的收入来源？", "Làm sao tạo nguồn thu nhập không phụ thuộc vào làm thuê?"),
            (66, HOW_TYPE, "如何从一个人创业发展成一家公司？", "Làm sao phát triển từ kinh doanh một mình thành một công ty?"),
            (67, HOW_TYPE, "普通人如何积累自己的第一桶金？", "Người bình thường tích lũy khoản vốn đầu tiên thế nào?"),
            (68, HOW_TYPE, "做生意如何实现长期增长？", "Kinh doanh thế nào để tăng trưởng dài hạn?"),
        ]),
    ),
    TopicSeed(
        code="T16",
        sort_order=6,
        name_vi="16. Quản lý thời gian, sức khỏe và cân bằng cuộc sống",
        source_set="Bộ 2 - Mở rộng",
        priority_group="Nhóm A - Ưu tiên cao",
        stage="Phát triển",
        description_vi="Quản trị năng lượng, tránh kiệt sức (burnout), giảm lo âu và cân bằng giữa sự nghiệp – gia đình.",
        target_audience="Đàn ông 35–45 tuổi đang khởi nghiệp cần giữ sức khỏe và cân bằng gia đình",
        keywords=_kws([
            (28, WHY_TYPE, "做生意每天工作多少小时", "Làm kinh doanh mỗi ngày cần làm việc bao nhiêu tiếng?"),
            (29, WHY_TYPE, "创业太累了怎么办", "Khởi nghiệp quá mệt mỏi thì phải làm sao?"),
            (30, WHY_TYPE, "为什么创业者容易焦虑", "Vì sao người khởi nghiệp dễ lo âu?"),
            (69, HOW_TYPE, "创业者如何平衡工作和生活", "Người khởi nghiệp cân bằng công việc và cuộc sống thế nào?"),
            (70, HOW_TYPE, "创业如何避免过度劳累", "Khởi nghiệp làm sao tránh làm việc quá sức?"),
            (71, HOW_TYPE, "男人如何兼顾事业和家庭", "Đàn ông cân bằng sự nghiệp và gia đình thế nào?"),
            (72, HOW_TYPE, "创业者如何管理自己的时间", "Người khởi nghiệp quản lý thời gian thế nào?"),
            (73, HOW_TYPE, "创业期间如何照顾家庭", "Trong thời gian khởi nghiệp làm sao chăm lo gia đình?"),
            (74, HOW_TYPE, "创业者如何保持身体健康", "Người khởi nghiệp duy trì sức khỏe thế nào?"),
            (75, HOW_TYPE, "如何避免创业 burnout", "Làm sao tránh kiệt sức khi khởi nghiệp?"),
        ]),
    ),
    TopicSeed(
        code="T17",
        sort_order=7,
        name_vi="17. Thất bại, khủng hoảng và cách bảo vệ bản thân",
        source_set="Bộ 2 - Mở rộng",
        priority_group="Nhóm A - Ưu tiên cao",
        stage="Chuẩn bị",
        description_vi="Nhìn thẳng vào nguyên nhân thất bại, tâm lý đứng dậy sau vấp ngã và tư duy quản trị rủi ro tối đa.",
        target_audience="Người 35–45 tuổi cần nguyên tắc cắt lỗ, bảo vệ tài sản gia đình và đứng dậy sau vấp ngã",
        keywords=_kws([
            (31, WHY_TYPE, "第一次创业失败的原因", "Nguyên nhân thất bại khi khởi nghiệp lần đầu"),
            (32, WHY_TYPE, "创业最容易踩哪些坑", "Khởi nghiệp dễ mắc phải những cái bẫy nào?"),
            (33, WHY_TYPE, "创业失败后如何调整心态", "Sau thất bại kinh doanh điều chỉnh tâm lý thế nào?"),
            (34, WHY_TYPE, "创业要不要给自己留退路", "Khởi nghiệp có nên để lại đường lui cho mình không?"),
            (35, WHY_TYPE, "什么情况下应该及时止损", "Trong trường hợp nào nên kịp thời dừng lỗ?"),
            (76, HOW_TYPE, "创业失败后如何重新开始", "Khởi nghiệp thất bại thì làm sao bắt đầu lại?"),
            (77, HOW_TYPE, "创业失败负债了怎么办", "Khởi nghiệp thất bại, mắc nợ thì phải làm sao?"),
            (78, HOW_TYPE, "如何避免创业中的重大错误", "Làm sao tránh những sai lầm lớn khi khởi nghiệp?"),
            (79, HOW_TYPE, "创业如何控制最大亏损", "Khởi nghiệp làm sao giới hạn mức thua lỗ tối đa?"),
            (80, HOW_TYPE, "做生意如何保护家庭资产", "Kinh doanh làm sao bảo vệ tài sản gia đình?"),
        ]),
    ),
    TopicSeed(
        code="T20",
        sort_order=8,
        name_vi="20. Tâm lý người làm chủ – Những điều phải thay đổi khi trở thành ông chủ",
        source_set="Bộ 2 - Mở rộng",
        priority_group="Nhóm A - Ưu tiên cao",
        stage="Phát triển",
        description_vi="Tư duy cốt lõi của ông chủ thực thụ: tầm nhìn, điều tối kỵ và sự lột xác khi bước ra làm chủ.",
        target_audience="Người mới chuyển sang làm chủ hoặc muốn nâng tầm tư duy & tầm nhìn kinh doanh",
        keywords=_kws([
            (36, WHY_TYPE, "从员工到老板最大的转变是什么", "Sự thay đổi lớn nhất khi từ nhân viên trở thành ông chủ là gì?"),
            (37, WHY_TYPE, "当老板以后才明白的道理", "Những điều chỉ khi làm ông chủ mới hiểu"),
            (38, WHY_TYPE, "为什么老板不能只顾自己赚钱", "Tại sao ông chủ không thể chỉ nghĩ đến việc kiếm tiền cho bản thân?"),
            (39, WHY_TYPE, "做老板最重要的能力是什么", "Năng lực quan trọng nhất của người làm chủ là gì?"),
            (40, WHY_TYPE, "老板和打工人的思维差别", "Sự khác biệt tư duy giữa ông chủ và người làm thuê"),
            (41, WHY_TYPE, "真正厉害的老板都在想什么", "Những ông chủ thực sự giỏi thường suy nghĩ điều gì?"),
            (42, WHY_TYPE, "创业者必须戒掉哪些坏习惯", "Người khởi nghiệp cần từ bỏ những thói quen xấu nào?"),
            (43, WHY_TYPE, "为什么勤奋的人不一定能当老板", "Tại sao người chăm chỉ chưa chắc đã làm chủ được?"),
            (44, WHY_TYPE, "做生意最忌讳的是什么", "Điều tối kỵ nhất khi kinh doanh là gì?"),
            (45, WHY_TYPE, "一个成熟的生意人应该具备什么格局", "Một người kinh doanh trưởng thành cần có tầm nhìn như thế nào?"),
        ]),
    ),

    # ── NHÓM B - ƯU TIÊN TB (9 chủ đề Cách làm & Triển khai) ─────────────────
    TopicSeed(
        code="T03",
        sort_order=9,
        name_vi="03. Ít vốn, bắt đầu từ con số 0",
        source_set="Bộ 1 - Nền tảng",
        priority_group="Nhóm B - Ưu tiên TB",
        stage="Chuẩn bị",
        description_vi="Khởi đầu với vốn nhỏ, không quan hệ, cách chọn mô hình ít rủi ro và phân bổ vốn ban đầu.",
        target_audience="Người khởi nghiệp lần đầu vốn mỏng, chưa có sẵn mối quan hệ hay nguồn lực lớn",
        keywords=_kws([
            (102, HOW_TYPE, "普通人没钱没资源怎么创业？", "Người bình thường không tiền, không nguồn lực thì khởi nghiệp thế nào?"),
            (103, HOW_TYPE, "只有几万块钱可以做什么生意？", "Chỉ có vài chục nghìn tệ thì có thể kinh doanh gì?"),
            (104, HOW_TYPE, "小本创业做什么项目比较靠谱？", "Vốn nhỏ thì nên làm dự án kinh doanh nào đáng tin?"),
            (105, HOW_TYPE, "零经验零资源，怎么开始做生意？", "Không kinh nghiệm, không nguồn lực thì bắt đầu kinh doanh thế nào?"),
            (106, HOW_TYPE, "一个人创业做什么最合适？", "Một người tự khởi nghiệp thì làm gì phù hợp nhất?"),
            (107, HOW_TYPE, "如何从摆地摊开始做生意？", "Làm thế nào bắt đầu kinh doanh từ bán hàng vỉa hè?"),
            (108, HOW_TYPE, "低成本创业有哪些真实项目？", "Có những mô hình khởi nghiệp vốn thấp thực tế nào?"),
            (109, HOW_TYPE, "没有门路，普通人怎么找到创业项目？", "Không có mối quan hệ, người bình thường tìm dự án khởi nghiệp thế nào?"),
            (110, HOW_TYPE, "创业启动资金应该怎么分配？", "Nên phân bổ vốn khởi nghiệp ban đầu thế nào?"),
            (111, HOW_TYPE, "怎样用小生意慢慢积累第一桶金？", "Làm sao tích lũy khoản vốn đầu tiên từ việc kinh doanh nhỏ?"),
        ]),
    ),
    TopicSeed(
        code="T04",
        sort_order=10,
        name_vi="04. Chọn ngành nghề và mô hình kinh doanh",
        source_set="Bộ 1 - Nền tảng",
        priority_group="Nhóm B - Ưu tiên TB",
        stage="Chuẩn bị",
        description_vi="Lựa chọn ngành nghề theo địa bàn (huyện, nông thôn, thành phố) và mô hình bền vững.",
        target_audience="Người 30–45 tuổi tìm ngành nghề thực tế & mô hình đại lý/kinh doanh bền vững",
        keywords=_kws([
            (81, WHY_TYPE, "未来几年什么行业适合普通人创业？", "Vài năm tới ngành nào phù hợp để người bình thường khởi nghiệp?"),
            (82, WHY_TYPE, "实体店现在还能不能做？", "Hiện nay còn có thể kinh doanh cửa hàng truyền thống không?"),
            (83, WHY_TYPE, "做加盟好还是自己创立品牌好？", "Nên kinh doanh nhượng quyền hay tự xây dựng thương hiệu?"),
            (84, WHY_TYPE, "做批发和做零售哪个更适合新手？", "Bán buôn và bán lẻ, hình thức nào phù hợp người mới hơn?"),
            (85, WHY_TYPE, "什么生意可以长期稳定经营？", "Kinh doanh gì có thể duy trì ổn định lâu dài?"),
            (112, HOW_TYPE, "现在做什么生意比较赚钱？", "Hiện nay kinh doanh gì tương đối có lãi?"),
            (113, HOW_TYPE, "适合中年男人做的生意有哪些？", "Có những mô hình kinh doanh nào phù hợp với đàn ông trung niên?"),
            (114, HOW_TYPE, "县城做什么生意比较有前景？", "Ở thị trấn/huyện nên kinh doanh gì có triển vọng?"),
            (115, HOW_TYPE, "农村人创业做什么项目好？", "Người ở nông thôn nên khởi nghiệp với dự án gì?"),
            (116, HOW_TYPE, "如何找到适合自己的创业方向？", "Làm sao tìm được hướng khởi nghiệp phù hợp với bản thân?"),
        ]),
    ),
    TopicSeed(
        code="T05",
        sort_order=11,
        name_vi="05. Tìm khách hàng và bán hàng",
        source_set="Bộ 1 - Nền tảng",
        priority_group="Nhóm B - Ưu tiên TB",
        stage="Hành động",
        description_vi="Kỹ năng thực chiến tìm khách hàng đầu tiên, xử lý từ chối, chốt đơn và xây kênh bán hàng.",
        target_audience="Người mới làm chủ, đại lý mới cần mở thị trường và có đơn hàng đầu tiên",
        keywords=_kws([
            (86, WHY_TYPE, "做生意靠人脉还是靠产品？", "Kinh doanh dựa vào quan hệ hay dựa vào sản phẩm?"),
            (117, HOW_TYPE, "刚开始做生意怎么找客户？", "Mới bắt đầu kinh doanh thì tìm khách hàng thế nào?"),
            (118, HOW_TYPE, "没有客户资源怎么把产品卖出去？", "Không có nguồn khách hàng thì bán sản phẩm bằng cách nào?"),
            (119, HOW_TYPE, "做生意如何快速打开市场？", "Kinh doanh thế nào để nhanh chóng mở rộng thị trường?"),
            (120, HOW_TYPE, "新手销售应该怎么跟客户沟通？", "Người mới bán hàng nên giao tiếp với khách thế nào?"),
            (121, HOW_TYPE, "客户嫌贵的时候应该怎么回答？", "Khi khách chê đắt thì nên trả lời thế nào?"),
            (122, HOW_TYPE, "如何提高成交率和复购率？", "Làm sao tăng tỷ lệ chốt đơn và tỷ lệ khách mua lại?"),
            (123, HOW_TYPE, "不会销售的人怎么开始做生意？", "Người không biết bán hàng bắt đầu kinh doanh thế nào?"),
            (124, HOW_TYPE, "如何建立自己的客户渠道？", "Làm thế nào xây dựng kênh khách hàng riêng?"),
            (125, HOW_TYPE, "小老板如何打造自己的销售团队？", "Chủ kinh doanh nhỏ xây dựng đội ngũ bán hàng thế nào?"),
        ]),
    ),
    TopicSeed(
        code="T06",
        sort_order=12,
        name_vi="06. Vận hành, dòng tiền và quản lý rủi ro",
        source_set="Bộ 1 - Nền tảng",
        priority_group="Nhóm B - Ưu tiên TB",
        stage="Hành động",
        description_vi="Quản lý sổ sách, dòng tiền, kiểm soát chi phí, quản lý nhân sự nhỏ và tối ưu hiệu suất.",
        target_audience="Chủ hộ kinh doanh, founder mới lập nghiệp cần giữ dòng tiền an toàn",
        keywords=_kws([
            (87, WHY_TYPE, "做生意最重要的是现金流吗？", "Điều quan trọng nhất khi kinh doanh có phải là dòng tiền không?"),
            (88, WHY_TYPE, "如何判断一个生意能不能赚钱？", "Làm sao đánh giá một việc kinh doanh có kiếm được tiền không?"),
            (126, HOW_TYPE, "小生意怎么记账和管钱？", "Kinh doanh nhỏ ghi sổ và quản lý tiền thế nào?"),
            (127, HOW_TYPE, "创业初期如何控制成本？", "Giai đoạn đầu khởi nghiệp kiểm soát chi phí thế nào?"),
            (128, HOW_TYPE, "做生意怎样避免亏损？", "Kinh doanh thế nào để tránh thua lỗ?"),
            (129, HOW_TYPE, "创业失败后欠了债怎么办？", "Khởi nghiệp thất bại và mắc nợ thì phải làm sao?"),
            (130, HOW_TYPE, "小公司如何管理员工？", "Công ty nhỏ quản lý nhân viên thế nào?"),
            (131, HOW_TYPE, "一个人做生意如何提高效率？", "Một người kinh doanh làm sao nâng cao hiệu suất?"),
            (132, HOW_TYPE, "生意收入不稳定怎么办？", "Thu nhập kinh doanh không ổn định thì phải làm sao?"),
            (133, HOW_TYPE, "如何建立长期赚钱的商业模式？", "Làm sao xây dựng mô hình kinh doanh tạo thu nhập lâu dài?"),
        ]),
    ),
    TopicSeed(
        code="T10",
        sort_order=13,
        name_vi="10. Kiểm chứng ý tưởng kinh doanh – Có nên làm hay không?",
        source_set="Bộ 2 - Mở rộng",
        priority_group="Nhóm B - Ưu tiên TB",
        stage="Chuẩn bị",
        description_vi="Kiểm chứng nhu cầu thị trường, tránh bỏ vốn sai chỗ và đánh giá tính khả thi dự án.",
        target_audience="Người đang đánh giá sản phẩm, thị trường trước khi xuống tiền",
        keywords=_kws([
            (89, WHY_TYPE, "如何判断一个项目值不值得做", "Làm sao đánh giá một dự án có đáng làm không?"),
            (90, WHY_TYPE, "什么产品有市场前景", "Sản phẩm nào có triển vọng thị trường?"),
            (91, WHY_TYPE, "如何判断产品有没有市场", "Làm sao biết sản phẩm có thị trường hay không?"),
            (92, WHY_TYPE, "普通人如何发现商业机会", "Người bình thường tìm kiếm cơ hội kinh doanh thế nào?"),
            (134, HOW_TYPE, "创业项目怎么选择", "Lựa chọn dự án khởi nghiệp thế nào?"),
            (135, HOW_TYPE, "如何验证一个创业项目", "Làm sao kiểm chứng một dự án khởi nghiệp?"),
            (136, HOW_TYPE, "市场需求怎么调查", "Khảo sát nhu cầu thị trường thế nào?"),
            (137, HOW_TYPE, "如何找到市场空白", "Làm sao tìm ra khoảng trống thị trường?"),
            (138, HOW_TYPE, "创业前需要做哪些市场调研", "Trước khi khởi nghiệp cần nghiên cứu thị trường những gì?"),
            (139, HOW_TYPE, "创业选错方向怎么办", "Chọn sai hướng khởi nghiệp thì phải làm sao?"),
        ]),
    ),
    TopicSeed(
        code="T11",
        sort_order=14,
        name_vi="11. Tìm nguồn hàng, nhà cung cấp và quản lý sản phẩm",
        source_set="Bộ 2 - Mở rộng",
        priority_group="Nhóm B - Ưu tiên TB",
        stage="Chuẩn bị",
        description_vi="Tìm nhà cung cấp uy tín, tối ưu giá vốn, quản lý tồn kho và tạo lợi thế sản phẩm.",
        target_audience="Người chuẩn bị nhập hàng, làm đại lý, nhà phân phối sản phẩm",
        keywords=_kws([
            (140, HOW_TYPE, "新手如何寻找货源", "Người mới tìm nguồn hàng thế nào?"),
            (141, HOW_TYPE, "做生意怎么找供应商", "Kinh doanh thì tìm nhà cung cấp ra sao?"),
            (142, HOW_TYPE, "如何找到靠谱的厂家", "Làm sao tìm được nhà sản xuất đáng tin cậy?"),
            (143, HOW_TYPE, "如何选择优质产品", "Làm thế nào chọn sản phẩm chất lượng tốt?"),
            (144, HOW_TYPE, "进货渠道有哪些", "Có những kênh nhập hàng nào?"),
            (145, HOW_TYPE, "如何降低进货成本", "Làm sao giảm chi phí nhập hàng?"),
            (146, HOW_TYPE, "新手进货需要注意什么", "Người mới nhập hàng cần chú ý điều gì?"),
            (147, HOW_TYPE, "如何判断供应商是否可靠", "Làm sao đánh giá nhà cung cấp có đáng tin không?"),
            (148, HOW_TYPE, "产品库存怎么管理", "Quản lý tồn kho sản phẩm thế nào?"),
            (149, HOW_TYPE, "如何打造自己的产品优势", "Làm sao tạo lợi thế riêng cho sản phẩm?"),
        ]),
    ),
    TopicSeed(
        code="T12",
        sort_order=15,
        name_vi="12. Hợp tác kinh doanh, tìm người đồng hành và đối tác",
        source_set="Bộ 2 - Mở rộng",
        priority_group="Nhóm B - Ưu tiên TB",
        stage="Chuẩn bị",
        description_vi="Chọn đối tác đáng tin, chia lợi nhuận, tránh mâu thuẫn góp vốn và thiết kế cơ chế rút lui.",
        target_audience="Người tìm đối tác góp vốn, đồng sáng lập hoặc hợp tác phân phối",
        keywords=_kws([
            (93, WHY_TYPE, "什么样的人适合做合伙人", "Người như thế nào phù hợp làm đối tác?"),
            (94, WHY_TYPE, "创业到底要不要找合伙人", "Khởi nghiệp có nên tìm người hợp tác không?"),
            (95, WHY_TYPE, "朋友之间可以合伙做生意吗", "Bạn bè có nên cùng nhau kinh doanh không?"),
            (96, WHY_TYPE, "合伙做生意最怕什么", "Điều đáng sợ nhất khi hợp tác kinh doanh là gì?"),
            (150, HOW_TYPE, "创业找合伙人需要注意什么", "Tìm người đồng sáng lập cần chú ý điều gì?"),
            (151, HOW_TYPE, "合伙做生意怎么分配利润", "Hợp tác kinh doanh chia lợi nhuận thế nào?"),
            (152, HOW_TYPE, "合伙创业如何避免矛盾", "Làm sao tránh mâu thuẫn khi khởi nghiệp chung?"),
            (153, HOW_TYPE, "如何选择靠谱的合作伙伴", "Làm sao chọn được đối tác đáng tin cậy?"),
            (154, HOW_TYPE, "创业合伙人退出机制怎么设计", "Thiết kế cơ chế rút lui của người đồng sáng lập thế nào?"),
            (155, HOW_TYPE, "做生意如何建立信任关系", "Làm kinh doanh xây dựng lòng tin thế nào?"),
        ]),
    ),
    TopicSeed(
        code="T14",
        sort_order=16,
        name_vi="14. Xây dựng thương hiệu, marketing và phát triển thị trường",
        source_set="Bộ 2 - Mở rộng",
        priority_group="Nhóm B - Ưu tiên TB",
        stage="Phát triển",
        description_vi="Xây thương hiệu cá nhân/doanh nghiệp nhỏ, tạo sự khác biệt và marketing chi phí thấp.",
        target_audience="Chủ kinh doanh nhỏ, đại lý muốn tạo khác biệt và hút khách chủ động",
        keywords=_kws([
            (156, HOW_TYPE, "小生意如何打造品牌", "Kinh doanh nhỏ xây dựng thương hiệu thế nào?"),
            (157, HOW_TYPE, "普通人如何做个人品牌", "Người bình thường xây dựng thương hiệu cá nhân thế nào?"),
            (158, HOW_TYPE, "没有品牌怎么卖产品", "Không có thương hiệu thì bán sản phẩm thế nào?"),
            (159, HOW_TYPE, "如何让客户记住自己的品牌", "Làm sao để khách hàng ghi nhớ thương hiệu?"),
            (160, HOW_TYPE, "小企业如何做营销", "Doanh nghiệp nhỏ làm marketing thế nào?"),
            (161, HOW_TYPE, "低成本营销方法", "Các phương pháp marketing chi phí thấp"),
            (162, HOW_TYPE, "如何打造产品差异化", "Làm sao tạo sự khác biệt cho sản phẩm?"),
            (163, HOW_TYPE, "如何让客户主动找上门", "Làm sao để khách hàng chủ động tìm đến?"),
            (164, HOW_TYPE, "传统生意如何做线上营销", "Kinh doanh truyền thống làm marketing online thế nào?"),
            (165, HOW_TYPE, "如何利用短视频推广产品", "Làm sao sử dụng video ngắn để quảng bá sản phẩm?"),
        ]),
    ),
    TopicSeed(
        code="T18",
        sort_order=17,
        name_vi="18. Tìm người hướng dẫn, học hỏi và xây dựng mạng lưới quan hệ",
        source_set="Bộ 2 - Mở rộng",
        priority_group="Nhóm B - Ưu tiên TB",
        stage="Phát triển",
        description_vi="Rút ngắn thời gian thử sai qua cố vấn, sách, case study và xây dựng quan hệ kinh doanh.",
        target_audience="Người muốn tìm người dẫn dắt, cộng đồng kinh doanh và đối tác chất lượng",
        keywords=_kws([
            (97, WHY_TYPE, "创业新手应该向谁学习", "Người mới khởi nghiệp nên học hỏi ai?"),
            (98, WHY_TYPE, "做生意需要认识哪些人", "Làm kinh doanh cần quen biết những ai?"),
            (99, WHY_TYPE, "创业经验分享和真实案例", "Chia sẻ kinh nghiệm và trường hợp khởi nghiệp thực tế"),
            (100, WHY_TYPE, "成功老板的经营经验", "Kinh nghiệm quản lý của những ông chủ thành công"),
            (101, WHY_TYPE, "创业初期最需要什么资源", "Giai đoạn đầu khởi nghiệp cần nguồn lực gì nhất?"),
            (166, HOW_TYPE, "如何找到创业导师", "Làm sao tìm được người cố vấn khởi nghiệp?"),
            (167, HOW_TYPE, "创业者如何拓展人脉", "Người khởi nghiệp mở rộng quan hệ thế nào?"),
            (168, HOW_TYPE, "创业新手必读的书籍", "Những cuốn sách người mới khởi nghiệp nên đọc"),
            (169, HOW_TYPE, "如何向成功企业家学习", "Làm sao học hỏi từ những doanh nhân thành công?"),
            (170, HOW_TYPE, "创业者如何建立商业人脉", "Người khởi nghiệp xây dựng mạng lưới quan hệ kinh doanh thế nào?"),
        ]),
    ),

    # ── NHÓM C - BỔ TRỢ (3 chủ đề) ───────────────────────────────────────────
    TopicSeed(
        code="T13",
        sort_order=18,
        name_vi="13. Pháp lý, thuế và những vấn đề ít người mới để ý",
        source_set="Bộ 2 - Mở rộng",
        priority_group="Nhóm C - Bổ trợ",
        stage="Hành động",
        description_vi="Thủ tục đăng ký kinh doanh, hợp đồng, tối ưu thuế hợp pháp và phòng ngừa rủi ro pháp lý.",
        target_audience="Người chuẩn bị mở hộ kinh doanh/công ty và ký hợp đồng thương mại",
        keywords=_kws([
            (171, WHY_TYPE, "个体户和公司有什么区别", "Hộ kinh doanh cá thể và công ty khác nhau thế nào?"),
            (177, HOW_TYPE, "创业需要办理哪些手续", "Khởi nghiệp cần làm những thủ tục gì?"),
            (178, HOW_TYPE, "开公司需要什么条件", "Thành lập công ty cần điều kiện gì?"),
            (179, HOW_TYPE, "做生意如何合法避税", "Kinh doanh làm sao tối ưu thuế hợp pháp?"),
            (180, HOW_TYPE, "创业需要了解哪些法律知识", "Khởi nghiệp cần biết những kiến thức pháp luật nào?"),
            (181, HOW_TYPE, "合同签订需要注意什么", "Ký hợp đồng cần chú ý điều gì?"),
            (182, HOW_TYPE, "做生意如何保护自己的权益", "Kinh doanh làm sao bảo vệ quyền lợi của mình?"),
            (183, HOW_TYPE, "创业如何规避法律风险", "Khởi nghiệp làm sao hạn chế rủi ro pháp lý?"),
            (184, HOW_TYPE, "公司注册流程和费用", "Quy trình và chi phí đăng ký công ty"),
            (185, HOW_TYPE, "创业初期财税怎么处理", "Giai đoạn đầu khởi nghiệp xử lý thuế và kế toán thế nào?"),
        ]),
    ),
    TopicSeed(
        code="T15",
        sort_order=19,
        name_vi="15. Công nghệ, AI và kinh doanh thời đại mới",
        source_set="Bộ 2 - Mở rộng",
        priority_group="Nhóm C - Bổ trợ",
        stage="Hành động",
        description_vi="Ứng dụng AI, video ngắn và kết hợp online–offline để tinh gọn nhân sự, tăng hiệu suất.",
        target_audience="Chủ kinh doanh nhỏ muốn vận hành tinh gọn bằng AI và online",
        keywords=_kws([
            (186, HOW_TYPE, "AI如何帮助普通人创业", "AI giúp người bình thường khởi nghiệp thế nào?"),
            (187, HOW_TYPE, "一个人如何利用AI做生意", "Một người sử dụng AI để kinh doanh thế nào?"),
            (188, HOW_TYPE, "AI创业项目有哪些", "Có những dự án khởi nghiệp nào liên quan đến AI?"),
            (189, HOW_TYPE, "如何利用人工智能赚钱", "Làm sao sử dụng trí tuệ nhân tạo để kiếm tiền?"),
            (190, HOW_TYPE, "小老板必备的AI工具", "Những công cụ AI chủ kinh doanh nhỏ nên có"),
            (191, HOW_TYPE, "如何用AI提高工作效率", "Làm sao sử dụng AI nâng cao hiệu suất làm việc?"),
            (192, HOW_TYPE, "传统行业如何转型互联网", "Ngành kinh doanh truyền thống chuyển đổi sang Internet thế nào?"),
            (193, HOW_TYPE, "如何利用短视频做生意", "Làm sao sử dụng video ngắn để kinh doanh?"),
            (194, HOW_TYPE, "线上线下如何结合经营", "Kết hợp kinh doanh online và offline thế nào?"),
            (195, HOW_TYPE, "一个人如何经营一家公司", "Một người vận hành một công ty thế nào?"),
        ]),
    ),
    TopicSeed(
        code="T19",
        sort_order=20,
        name_vi="19. Nhượng quyền, mua lại cơ sở kinh doanh và tiếp quản công việc có sẵn",
        source_set="Bộ 2 - Mở rộng",
        priority_group="Nhóm C - Bổ trợ",
        stage="Chuẩn bị",
        description_vi="Đánh giá nhượng quyền, mua lại cửa hàng đang chạy và tiếp quản mô hình có sẵn.",
        target_audience="Người cân nhắc nhượng quyền, sang nhượng mặt bằng hoặc nhận phân phối có sẵn",
        keywords=_kws([
            (172, WHY_TYPE, "普通人适合做加盟生意吗", "Người bình thường có phù hợp kinh doanh nhượng quyền không?"),
            (173, WHY_TYPE, "创业加盟和自己开店哪个好", "Khởi nghiệp nhượng quyền hay tự mở cửa hàng tốt hơn?"),
            (174, WHY_TYPE, "买一家现成的店铺值得吗", "Có đáng mua lại một cửa hàng đang hoạt động không?"),
            (175, WHY_TYPE, "早餐加盟店的盈利模式", "Mô hình lợi nhuận của cửa hàng nhượng quyền"),
            (176, WHY_TYPE, "为什么很多加盟店会倒闭", "Tại sao nhiều cửa hàng nhượng quyền thất bại?"),
            (196, HOW_TYPE, "加盟一个品牌需要多少钱", "Nhượng quyền một thương hiệu cần bao nhiêu tiền?"),
            (197, HOW_TYPE, "如何判断加盟项目是否靠谱", "Làm sao đánh giá dự án nhượng quyền có đáng tin không?"),
            (198, HOW_TYPE, "如何接手别人经营的生意", "Làm sao tiếp quản công việc kinh doanh của người khác?"),
            (199, HOW_TYPE, "收购小生意需要注意什么", "Mua lại một cơ sở kinh doanh nhỏ cần chú ý gì?"),
            (200, HOW_TYPE, "如何低成本接手一家店", "Làm sao tiếp quản một cửa hàng với chi phí thấp?"),
        ]),
    ),
]


SUGGESTED_TITLES: List[SuggestedTitleSeed] = [
    SuggestedTitleSeed(1, WHY_TYPE, "为什么很多第一次创业的人都会失败？", "Tại sao phần lớn người khởi nghiệp lần đầu đều thất bại?", "Thức tỉnh"),
    SuggestedTitleSeed(2, WHY_TYPE, "创业到底应该先找项目还是先找客户？", "Khởi nghiệp nên tìm sản phẩm trước hay tìm khách hàng trước?", "Chuẩn bị"),
    SuggestedTitleSeed(3, WHY_TYPE, "没有靠谱的合伙人，宁愿一个人干吗？", "Không tìm được đối tác đáng tin, thà tự làm một mình?", "Chuẩn bị"),
    SuggestedTitleSeed(4, WHY_TYPE, "做生意最重要的是产品还是渠道？", "Kinh doanh quan trọng sản phẩm hay kênh phân phối?", "Hành động"),
    SuggestedTitleSeed(5, WHY_TYPE, "为什么有些人很努力却一直赚不到钱？", "Tại sao có người rất chăm chỉ nhưng mãi không kiếm được tiền?", "Thức tỉnh"),
    SuggestedTitleSeed(6, WHY_TYPE, "40岁创业，最不能犯的错误是什么？", "Khởi nghiệp ở tuổi 40, sai lầm nào tuyệt đối không được mắc?", "Chuẩn bị"),
    SuggestedTitleSeed(7, WHY_TYPE, "创业第一年最重要的事情是什么？", "Điều quan trọng nhất trong năm đầu khởi nghiệp là gì?", "Hành động"),
    SuggestedTitleSeed(8, WHY_TYPE, "为什么生意越做越大，手里却越没钱？", "Tại sao kinh doanh càng lớn nhưng trong tay lại càng ít tiền?", "Phát triển"),
    SuggestedTitleSeed(9, WHY_TYPE, "普通人创业，应该先学会销售还是管理？", "Người bình thường khởi nghiệp nên học bán hàng hay quản lý trước?", "Hành động"),
    SuggestedTitleSeed(10, WHY_TYPE, "做生意千万不要和什么样的人合作？", "Làm kinh doanh tuyệt đối không nên hợp tác với kiểu người nào?", "Chuẩn bị"),
    SuggestedTitleSeed(11, WHY_TYPE, "为什么有些小生意反而比大生意更赚钱？", "Tại sao một số việc kinh doanh nhỏ lại kiếm được nhiều tiền hơn việc lớn?", "Thức tỉnh"),
    SuggestedTitleSeed(12, WHY_TYPE, "创业最难的不是赚钱，而是什么？", "Điều khó nhất khi khởi nghiệp không phải kiếm tiền, vậy là gì?", "Phát triển"),
    SuggestedTitleSeed(13, WHY_TYPE, "一个男人到了40岁，应该给自己留什么退路？", "Một người đàn ông ở tuổi 40 nên chuẩn bị đường lui nào cho mình?", "Thức tỉnh"),
    SuggestedTitleSeed(14, HOW_TYPE, "没有经验的人如何判断一个项目靠不靠谱？", "Người không có kinh nghiệm đánh giá một dự án có đáng tin không thế nào?", "Chuẩn bị"),
    SuggestedTitleSeed(15, HOW_TYPE, "35岁以后，如何建立自己的第二事业？", "Sau tuổi 35, làm thế nào xây dựng sự nghiệp thứ hai?", "Thức tỉnh"),
]


HELPER_KEYWORDS: List[HelperKeywordSeed] = [
    HelperKeywordSeed(1, "真实案例", "Trường hợp thực tế", "Tìm câu chuyện kinh doanh"),
    HelperKeywordSeed(2, "经验分享", "Chia sẻ kinh nghiệm", "Tìm video kể trải nghiệm"),
    HelperKeywordSeed(3, "过来人忠告", "Lời khuyên người đi trước", "Tìm nội dung sâu sắc"),
    HelperKeywordSeed(4, "避坑指南", "Hướng dẫn tránh sai lầm", "Tìm bài học thực tế"),
    HelperKeywordSeed(5, "深度分析", "Phân tích chuyên sâu", "Tìm video phân tích"),
    HelperKeywordSeed(6, "老板思维", "Tư duy ông chủ", "Tìm nội dung tư duy làm chủ"),
    HelperKeywordSeed(7, "口播", "Video nói trực tiếp", "Tìm video dạng talking-head"),
    HelperKeywordSeed(8, "干货分享", "Chia sẻ kiến thức thực chiến", "Tìm nội dung có giá trị"),
    HelperKeywordSeed(9, "创业故事", "Câu chuyện khởi nghiệp", "Tìm câu chuyện truyền cảm hứng"),
    HelperKeywordSeed(10, "失败教训", "Bài học thất bại", "Tìm những câu chuyện cảnh tỉnh"),
]
