"""生成 examples/demo-conversation.jsonl（虚构两人私聊数据）。

固定 seed，输出确定性，CI/重复运行不会改 git diff。

用法：
  python scripts/gen_demo_data.py [--out PATH] [--start YYYY-MM-DD] [--days N]

数据特征（满足 O3-3 demo 数据集要求）：
- 虚构两人：张三 (demo_zs01) / 李四 (demo_ls01) —— 名字虚构、ID 不带 wxid_ 前缀
- 时间跨度默认 3 个月，每天 5-12 条对话
- 主题覆盖：事实查询 / 时间锚定 / 情感波动 / 兴趣偏好
- 总量 600-900 条，体积约 200KB
"""

from __future__ import annotations

import argparse
import json
import random
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "examples" / "demo-conversation.jsonl"

P1 = {"id": "demo_zs01", "name": "张三", "avatar": ""}
P2 = {"id": "demo_ls01", "name": "李四", "avatar": ""}

# 主题模板：(week_range, [(sender, text), ...])
# 用 round-robin 在每天的指定时间段随机选话题展开。
TOPICS: list[tuple[range, list[tuple[str, str]]]] = [
    (
        range(0, 7),
        [
            ("zs", "你好呀 ，前几天朋友介绍说你也喜欢摄影"),
            ("ls", "对啊！主要拍人像 ，你呢"),
            ("zs", "我偏风光 ，最近在玩长曝光"),
            ("ls", "羡慕 ，长曝要找环境很干净的地方"),
            ("zs", "周末打算去郊外那个废弃水库 ，要不要一起"),
            ("ls", "这周末我有班 ，下周可以"),
        ],
    ),
    (
        range(7, 14),
        [
            ("zs", "下周六去拍水库怎么样"),
            ("ls", "好啊 ，几点出发"),
            ("zs", "早上 6 点接你 ，那个时间光线最柔"),
            ("ls", "我家在朝阳门 ，方便吗"),
            ("zs", "顺路 ，我从国贸过来"),
            ("ls", "成 ，到时候我带点早餐"),
            ("zs", "想吃豆浆油条还是煎饼"),
            ("ls", "煎饼吧 ，加两个蛋"),
        ],
    ),
    (
        range(14, 21),
        [
            ("zs", "上周六拍的照片洗出来了"),
            ("ls", "发我看看"),
            ("zs", "微信传图压得太狠 ，邮件给你原图"),
            ("ls", "你的邮箱我没有 ，发到我这个微信文件也行"),
            ("zs", "好 ，这就发"),
            ("ls", "这张水面映山的太棒了 ，构图很稳"),
            ("zs", "其实裁掉左下角那块石头才出来的"),
            ("ls", "下次想试试黑白 ，能不能教我"),
            ("zs", "周末出来喝咖啡聊吧 ，国贸星巴克怎么样"),
            ("ls", "周六下午两点行不"),
            ("zs", "约"),
        ],
    ),
    (
        range(21, 28),
        [
            ("ls", "今天有点不舒服 ，咖啡先取消了"),
            ("zs", "怎么了 ，要紧吗"),
            ("ls", "发烧 39 度 ，估计是流感"),
            ("zs", "去医院了吗"),
            ("ls", "在家躺着 ，喝了退烧药"),
            ("zs", "我下班路过给你买点粥送过去"),
            ("ls", "别 ，怕传给你 ，先在家挺挺"),
            ("zs", "那我点外卖给你 ，你住哪栋"),
            ("ls", "朝阳门内大街 18 号 6 层 ，门牌号到了我再告诉你"),
            ("zs", "白粥加几个咸鸭蛋够不"),
            ("ls", "再加点榨菜吧 ，太感动了"),
            ("zs", "明天好点告诉我"),
        ],
    ),
    (
        range(28, 35),
        [
            ("zs", "今天好点没"),
            ("ls", "退烧了 ，但人还是飘的"),
            ("zs", "周末再约咖啡吧 ，不急"),
            ("ls", "下下周吧 ，等彻底好"),
            ("zs", "随你 ，安心养"),
            ("ls", "其实挺后悔上周末出去玩"),
            ("zs", "怎么说"),
            ("ls", "拍照那天风大 ，估计就是那天吹感冒了"),
            ("zs", "下次注意保暖 ，我那天也咳嗽"),
            ("ls", "你也病了"),
            ("zs", "只是嗓子哑 ，没发烧"),
            ("ls", "下次出去拍片得带围巾"),
        ],
    ),
    (
        range(35, 42),
        [
            ("ls", "好多了 ，能出门了"),
            ("zs", "那周六的咖啡补回来"),
            ("ls", "成 ，还国贸星巴克"),
            ("zs", "下午两点见"),
            ("ls", "ok"),
            ("ls", "你那个长曝光的入门书叫什么"),
            ("zs", "《摄影笔记》"),
            ("ls", "记一下"),
            ("zs", "等会儿见面带给你 ，我那本翻烂了不在意"),
        ],
    ),
    (
        range(42, 49),
        [
            ("zs", "周六见面挺愉快"),
            ("ls", "嗯 ，书我开始翻了"),
            ("zs", "第三章光圈那一段最重要"),
            ("ls", "学到了 ，本来一直以为光圈越大越好"),
            ("zs", "拍人像可以 ，风光看场景"),
            ("ls", "下周末想约你看新出的那个纪录片"),
            ("zs", "什么纪录片"),
            ("ls", "《地球脉动 3》"),
            ("zs", "我也想看 ，三里屯那家影院"),
            ("ls", "对 ，下周六晚上的票我订了"),
            ("zs", "几点"),
            ("ls", "晚上 7 点半"),
            ("zs", "好 ，到时候见"),
        ],
    ),
    (
        range(49, 56),
        [
            ("ls", "纪录片真不错"),
            ("zs", "拍的太震撼了 ，那个深海章鱼"),
            ("ls", "对 ，配乐也很到位"),
            ("zs", "想去南极拍企鹅"),
            ("ls", "我也是 ，可惜路途远"),
            ("zs", "下个月放假打算去趟青海"),
            ("ls", "几号去"),
            ("zs", "5 月 1 号到 5 月 5 号"),
            ("ls", "回来给我看片"),
            ("zs", "肯定"),
        ],
    ),
    (
        range(56, 63),
        [
            ("zs", "突然想到一件事 ，你生日什么时候"),
            ("ls", "4 月 15 ，怎么"),
            ("zs", "就是想到了问一下"),
            ("ls", "你呢"),
            ("zs", "9 月 22"),
            ("ls", "处女座"),
            ("zs", "对 ，挑剔"),
            ("ls", "我天蝎 ，记仇"),
            ("zs", "互相伤害"),
            ("ls", "哈哈"),
        ],
    ),
    (
        range(63, 70),
        [
            ("zs", "明天就是你生日"),
            ("ls", "记得真清楚"),
            ("zs", "约你吃饭 ，钓鱼台那家"),
            ("ls", "太贵了吧"),
            ("zs", "一年一次没事"),
            ("ls", "那不好意思了 ，谢谢"),
            ("zs", "晚上 7 点 ，你最好别迟到"),
            ("ls", "保证不迟到"),
        ],
    ),
    (
        range(70, 77),
        [
            ("ls", "昨天的饭真的好吃"),
            ("zs", "你喜欢就好"),
            ("ls", "礼物也太用心了"),
            ("zs", "那本影集是我自己装订的"),
            ("ls", "看出来了 ，封面那张照片是水库那次拍的吧"),
            ("zs", "对 ，挑了 24 张"),
            ("ls", "我得好好收藏"),
            ("zs", "顺便青海 5 月 1 号那次还约不约"),
            ("ls", "去不了 ，我妈那几天要来北京"),
            ("zs", "行 ，回来再约"),
            ("ls", "下次国内长途算我一份"),
        ],
    ),
    (
        range(77, 84),
        [
            ("zs", "青海回来啦"),
            ("ls", "玩得怎么样"),
            ("zs", "茶卡盐湖那个倒影绝了"),
            ("ls", "下次必须带我"),
            ("zs", "下次去新疆吧"),
            ("ls", "想想就兴奋"),
            ("zs", "5 月底有个周末 ，去爬香山怎么样"),
            ("ls", "好啊 ，多久没爬山了"),
            ("zs", "5 月 31 号 ，周六早上 7 点出发"),
            ("ls", "记一下日历"),
        ],
    ),
    (
        range(84, 91),
        [
            ("zs", "明天就爬山了 ，带水带零食"),
            ("ls", "我准备了三明治和苹果"),
            ("zs", "我带饼干和巧克力"),
            ("ls", "明早 7 点东门见"),
            ("zs", "嗯"),
            ("ls", "今天的爬山特别值"),
            ("zs", "山顶那个视野第一次见"),
            ("ls", "下山时膝盖疼"),
            ("zs", "明天早点休息 ，过两天就好了"),
            ("ls", "嗯 ，谢谢你照顾"),
            ("zs", "客气什么"),
            ("ls", "下次再约 ，最近真的很开心"),
        ],
    ),
]


def gen_messages(start_date: datetime, days: int, seed: int = 20260525) -> list[dict]:
    rng = random.Random(seed)
    out: list[dict] = []
    msg_id_seq = 0

    for d in range(days):
        date = start_date + timedelta(days=d)
        week_idx = d // 7
        if week_idx >= len(TOPICS):
            break
        _, snippets = TOPICS[week_idx]
        # 每天用本周话题模板的一段或两段
        n_msgs_today = rng.randint(5, min(10, len(snippets)))
        # 起始小时随机：午饭 12 / 下班 19 / 睡前 22
        hour_anchor = rng.choice([12, 13, 19, 20, 21, 22])
        # 用滑动窗口取 n_msgs_today 条
        start_idx = rng.randint(0, max(0, len(snippets) - n_msgs_today))
        chosen = snippets[start_idx : start_idx + n_msgs_today]

        cur_dt = date.replace(hour=hour_anchor, minute=rng.randint(0, 30), second=0)
        for sender_code, text in chosen:
            sender_id = P1["id"] if sender_code == "zs" else P2["id"]
            sender_name = P1["name"] if sender_code == "zs" else P2["name"]
            msg_id_seq += 1
            out.append(
                {
                    "_type": "message",
                    "type": 0,
                    "timestamp": int(cur_dt.timestamp()),
                    "sender": sender_id,
                    "accountName": sender_name,
                    "content": text,
                    "platformMessageId": f"demo_{msg_id_seq:06d}",
                    "replyToMessageId": None,
                }
            )
            # 下一条间隔 30s ~ 5min
            cur_dt += timedelta(seconds=rng.randint(30, 300))

    return out


def write_jsonl(out_path: Path, msgs: list[dict]) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    # header
    lines.append(
        json.dumps(
            {
                "_type": "header",
                "version": "1.0",
                "exported_at": "2025-06-01T00:00:00Z",
                "meta": {"type": "private", "source": "deepseek-memoir demo (fictional)"},
            },
            ensure_ascii=False,
        )
    )
    # members
    for m in (P1, P2):
        lines.append(
            json.dumps(
                {
                    "_type": "member",
                    "platformId": m["id"],
                    "accountName": m["name"],
                    "avatar": m["avatar"],
                },
                ensure_ascii=False,
            )
        )
    # messages
    for m in msgs:
        lines.append(json.dumps(m, ensure_ascii=False))

    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--start", default="2025-03-01")
    parser.add_argument("--days", type=int, default=91)
    parser.add_argument("--seed", type=int, default=20260525)
    args = parser.parse_args()

    start = datetime.strptime(args.start, "%Y-%m-%d")
    msgs = gen_messages(start, args.days, seed=args.seed)
    write_jsonl(args.out, msgs)
    print(
        f"[gen_demo_data] 生成 {len(msgs)} 条消息 → {args.out} "
        f"({args.out.stat().st_size / 1024:.1f} KB)"
    )


if __name__ == "__main__":
    main()
