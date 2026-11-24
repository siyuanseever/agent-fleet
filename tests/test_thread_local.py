# -*- coding: utf-8 -*-
"""本地读完整对话：他自己发的另存一份，跟 inbox 拼起来（2026-11-13）。全部造数据，不碰 data/。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import dtwatch as dw  # noqa: E402

CID = "cidFAKEdm000000000000000000000000000000000="
CID2 = "cidFAKEgroup0000000000000000000000000000000="


def r(rid, t, text, cid=CID, me=False):
    d = {"id": rid, "cid": cid, "conv": "同事甲", "time": t, "text": text, "sender": "我" if me else "同事甲"}
    if me:
        d["self"] = True
    return d


class 拼对话(unittest.TestCase):
    def test_双方按时间排(self):
        inbox = [r("a", "2026-11-13 10:02:00", "好的")]
        sent = [r("b", "2026-11-13 10:01:00", "麻烦批一下", me=True)]
        rows = dw.thread_rows(inbox, sent, CID)
        self.assertEqual([x["id"] for x in rows], ["b", "a"])
        self.assertTrue(rows[0].get("self"))

    def test_只要这个通道_按起点和条数截(self):
        inbox = [r("a", "2026-11-13 09:00:00", "旧"), r("c", "2026-11-13 11:00:00", "别的群", cid=CID2),
                 r("d", "2026-11-13 12:00:00", "新")]
        sent = [r("b", "2026-11-13 10:00:00", "我说", me=True)]
        rows = dw.thread_rows(inbox, sent, CID, since="2026-11-13 09:30:00")
        self.assertEqual([x["id"] for x in rows], ["b", "d"])
        self.assertEqual([x["id"] for x in dw.thread_rows(inbox, sent, CID, limit=1)], ["d"])

    def test_同一条只出现一次(self):
        x = r("a", "2026-11-13 10:00:00", "好")
        self.assertEqual(len(dw.thread_rows([x, x], [], CID)), 1)


class 找通道(unittest.TestCase):
    convs = {CID: "同事甲", CID2: "某项目群-运营", "cidX": "某项目群-研发"}

    def test_cid_全名_包含(self):
        self.assertEqual(dw.resolve_conv(CID, self.convs), [CID])
        self.assertEqual(dw.resolve_conv("同事甲", self.convs), [CID])
        self.assertEqual(dw.resolve_conv("运营", self.convs), [CID2])

    def test_包含命中多个就都给出来(self):
        self.assertEqual(sorted(dw.resolve_conv("某项目群", self.convs)), sorted([CID2, "cidX"]))

    def test_找不到(self):
        self.assertEqual(dw.resolve_conv("不存在", self.convs), [])


class 自己发的存法(unittest.TestCase):
    def test_存成同形一行(self):
        m = {"openMessageId": "m1", "sender": "我", "createTime": "2026-11-13 10:00:00", "content": " 麻烦批一下 "}
        rec = dw.sent_record(m, CID, "同事甲", True, "2026-11-13 10:05:00")
        self.assertEqual(rec["text"], "麻烦批一下")
        self.assertTrue(rec["self"])
        self.assertEqual(rec["cid"], CID)


if __name__ == "__main__":
    unittest.main()
