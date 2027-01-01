"""First availability dates for the scoring template picker."""

# Limited characters: https://wuwatracker.com/banner-history (first banner).
# Characters without their own banner use their debut patch or availability date.
ROLE_RELEASE_DATES = {
    "1513": "2027-01-14",  # Lucielle
    "1213": "2026-12-22",  # Anna
    "1512": "2026-11-12",  # Lily
    "1312": "2026-10-22",  # Suoming
    "1311": "2026-09-30",  # Hsin
    "1309": "2026-09-30",  # Electro Rover
    "1310": "2026-09-30",
    "1212": "2026-09-10",  # Jingran
    "1413": "2026-08-20",  # Qingxiao
    "1110": "2026-07-30",  # Suisui
    "1610": "2026-07-10",  # Yangyang: Xuanling
    "1109": "2026-06-13",  # Lucilla
    "1511": "2026-06-08",  # Lucy
    "1308": "2026-06-08",  # Rebecca
    "1211": "2026-05-21",  # Denia
    "1108": "2026-04-30",  # Hiyuki
    "1412": "2026-03-19",  # Sigrika
    "1510": "2026-02-26",  # Luuk Herssen
    "1210": "2026-02-05",  # Aemeath
    "1209": "2026-01-15",  # Mornye
    "1509": "2025-12-25",  # Lynae
    "1307": "2025-12-11",  # Buling
    "1508": "2025-11-20",  # Chisa
    "1411": "2025-10-30",  # Qiuyuan
    "1208": "2025-10-09",  # Galbrena
    "1410": "2025-09-17",  # Iuno
    "1306": "2025-08-28",  # Augusta
    "1608": "2025-07-24",  # Phrolova
    "1207": "2025-07-03",  # Lupa
    "1409": "2025-06-12",  # Cartethyia
    "1407": "2025-05-22",  # Ciaccona
    "1507": "2025-04-29",  # Zani
    "1607": "2025-03-27",  # Cantarella
    "1406": "2025-03-27",  # Aero Rover
    "1408": "2025-03-27",
    "1206": "2025-03-06",  # Brant
    "1506": "2025-02-13",  # Phoebe
    "1606": "2025-01-23",  # Roccia
    "1107": "2025-01-02",  # Carlotta
    "1504": "2024-12-12",  # Lumi
    "1603": "2024-11-14",  # Camellya
    "1106": "2024-10-24",  # Youhu
    "1505": "2024-09-29",  # Shorekeeper
    "1305": "2024-09-07",  # Xiangli Yao
    "1105": "2024-08-15",  # Zhezhi
    "1205": "2024-07-22",  # Changli
    "1304": "2024-06-28",  # Jinhsi
    "1302": "2024-06-13",  # Yinlin
    "1404": "2024-05-23",  # Jiyan
}

# Launch roster. Preserve catalog order within a date.
for role_id in ("1102", "1103", "1104", "1202", "1203", "1204", "1301", "1303", "1402",
                "1403", "1405", "1501", "1502", "1503", "1601", "1602", "1604", "1605"):
    ROLE_RELEASE_DATES[role_id] = "2024-05-23"

ROLE_RELEASE_ORDER = {
    role_id: rank
    for rank, date in enumerate(sorted(set(ROLE_RELEASE_DATES.values()), reverse=True))
    for role_id, debut in ROLE_RELEASE_DATES.items()
    if debut == date
}
