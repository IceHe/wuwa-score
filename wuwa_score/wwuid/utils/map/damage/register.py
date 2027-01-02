from . import damage_1102
from . import damage_1103
from . import damage_1104
from . import damage_1105
from . import damage_1106
from . import damage_1107
from . import damage_1108
from . import damage_1109
from . import damage_1110
from . import damage_1202
from . import damage_1203
from . import damage_1204
from . import damage_1205
from . import damage_1206
from . import damage_1207
from . import damage_1208
from . import damage_1209
from . import damage_1210
from . import damage_1211
from . import damage_1212
from . import damage_1213
from . import damage_1301
from . import damage_1302
from . import damage_1303
from . import damage_1304
from . import damage_1305
from . import damage_1306
from . import damage_1307
from . import damage_1308
from . import damage_1310
from . import damage_1311
from . import damage_1312
from . import damage_1402
from . import damage_1403
from . import damage_1404
from . import damage_1405
from . import damage_1406
from . import damage_1407
from . import damage_1409
from . import damage_1410
from . import damage_1411
from . import damage_1412
from . import damage_1413
from . import damage_1502
from . import damage_1503
from . import damage_1504
from . import damage_1505
from . import damage_1506
from . import damage_1507
from . import damage_1508
from . import damage_1509
from . import damage_1510
from . import damage_1511
from . import damage_1512
from . import damage_1513
from . import damage_1601
from . import damage_1602
from . import damage_1603
from . import damage_1604
from . import damage_1606
from . import damage_1607
from . import damage_1608
from . import damage_1610
SPECIAL_ID_TO_MODULE = {
    "1408": "1406",  # 风主女 使用 风主男 的数据
    "1501": "1502",  # 光主男 使用 光主女 的数据
    "1605": "1604",  # 暗主男 使用 暗主女 的数据
    "1309": "1310",  # 雷主男 使用 雷主女 的数据
}
DETAILS = {
    "1102": damage_1102.damage_detail,
    "1103": damage_1103.damage_detail,
    "1104": damage_1104.damage_detail,
    "1105": damage_1105.damage_detail,
    "1106": damage_1106.damage_detail,
    "1107": damage_1107.damage_detail,
    "1108": damage_1108.damage_detail,
    "1109": damage_1109.damage_detail,
    "1110": damage_1110.damage_detail,
    "1202": damage_1202.damage_detail,
    "1203": damage_1203.damage_detail,
    "1204": damage_1204.damage_detail,
    "1205": damage_1205.damage_detail,
    "1206": damage_1206.damage_detail,
    "1207": damage_1207.damage_detail,
    "1208": damage_1208.damage_detail,
    "1209": damage_1209.damage_detail,
    "1210": damage_1210.damage_detail,
    "1211": damage_1211.damage_detail,
    "1212": damage_1212.damage_detail,
    "1213": damage_1213.damage_detail,
    "1301": damage_1301.damage_detail,
    "1302": damage_1302.damage_detail,
    "1303": damage_1303.damage_detail,
    "1304": damage_1304.damage_detail,
    "1305": damage_1305.damage_detail,
    "1306": damage_1306.damage_detail,
    "1307": damage_1307.damage_detail,
    "1308": damage_1308.damage_detail,
    "1310": damage_1310.damage_detail,
    "1311": damage_1311.damage_detail,
    "1312": damage_1312.damage_detail,
    "1402": damage_1402.damage_detail,
    "1403": damage_1403.damage_detail,
    "1404": damage_1404.damage_detail,
    "1405": damage_1405.damage_detail,
    "1406": damage_1406.damage_detail,
    "1407": damage_1407.damage_detail,
    "1409": damage_1409.damage_detail,
    "1410": damage_1410.damage_detail,
    "1411": damage_1411.damage_detail,
    "1412": damage_1412.damage_detail,
    "1413": damage_1413.damage_detail,
    "1502": damage_1502.damage_detail,
    "1503": damage_1503.damage_detail,
    "1504": damage_1504.damage_detail,
    "1505": damage_1505.damage_detail,
    "1506": damage_1506.damage_detail,
    "1507": damage_1507.damage_detail,
    "1508": damage_1508.damage_detail,
    "1509": damage_1509.damage_detail,
    "1510": damage_1510.damage_detail,
    "1511": damage_1511.damage_detail,
    "1512": damage_1512.damage_detail,
    "1513": damage_1513.damage_detail,
    "1601": damage_1601.damage_detail,
    "1602": damage_1602.damage_detail,
    "1603": damage_1603.damage_detail,
    "1604": damage_1604.damage_detail,
    "1606": damage_1606.damage_detail,
    "1607": damage_1607.damage_detail,
    "1608": damage_1608.damage_detail,
    "1610": damage_1610.damage_detail,
}
for alias, original in SPECIAL_ID_TO_MODULE.items():
    DETAILS[alias] = DETAILS[original]
