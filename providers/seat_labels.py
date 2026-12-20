"""Public, heuristic labels for commonly followed active brokerage branches."""

SEAT_LABELS = (
    (("拉萨团结路", "拉萨东环路", "拉萨南环路", "山南香曲东路"), "拉萨天团"),
    (("杭州上塘路",), "上塘路"),
    (("宁波桑田路",), "桑田路"),
    (("南京太平南路",), "作手新一系"),
    (("上海溧阳路",), "孙哥系"),
    (("绍兴解放大道", "绍兴人民中路"), "赵老哥系"),
    (("深圳益田路荣超商务中心",), "益田路"),
    (("北京呼家楼",), "呼家楼"),
    (("上海宛平南路", "上海江苏路", "杭州庆春路"), "章盟主系"),
    (("佛山季华六路", "佛山绿景路"), "佛山系"),
    (("重庆金开大道",), "金开大道"),
    (("华鑫证券上海分公司",), "华鑫上海"),
)


def identify_seat(name: str) -> str:
    value = str(name or "")
    for keywords, alias in SEAT_LABELS:
        if any(keyword in value for keyword in keywords):
            return alias
    return ""
