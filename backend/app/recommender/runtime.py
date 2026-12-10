"""
运行时选项装配：把 config.py 的默认开关 + 前端实验室的临时覆盖，
组装成 RecommendationEngine.recommend(options=...) 需要的字典。

单独抽出来是为了让 /api/recommend、/api/debug/*、负反馈替换推荐
三条链路共用完全相同的开关口径，避免「首页与实验室看到两套结果」。
所有覆盖只对本次请求生效，绝不写回 .env 或数据库。
"""
from ..config import (EE_ENABLED, EE_EPSILON, EXPOSURE_DEDUP_ENABLED,
                      MMR_ENABLED, MMR_LAMBDA, NEW_ITEM_PROXY_ENABLED)


def build_options(db, user_id: int, overrides: dict = None) -> dict:
    """
    :param overrides: 实验室传入的临时值，键可为
        mmr / mmr_lambda / ee / ee_epsilon / proxy / dedup / seed
        值为 None 表示「不覆盖，沿用默认」。
    """
    ov = {k: v for k, v in (overrides or {}).items() if v is not None}
    opts = {
        "mmr": bool(ov.get("mmr", MMR_ENABLED)),
        "mmr_lambda": float(ov.get("mmr_lambda", MMR_LAMBDA)),
        "ee": bool(ov.get("ee", EE_ENABLED)),
        "ee_epsilon": float(ov.get("ee_epsilon", EE_EPSILON)),
        "new_item_proxy": bool(ov.get("proxy", NEW_ITEM_PROXY_ENABLED)),
        "seed": int(ov.get("seed", 20261110)),
    }

    # 负反馈与曝光去重默认开启；实验室把 dedup 关掉时连 dislike 一起停用，
    # 方便现场对比「有/无反馈闭环」两版结果。
    dedup_on = bool(ov.get("dedup", EXPOSURE_DEDUP_ENABLED))
    if dedup_on:
        from .engine import engine
        opts.update(engine.feedback_options(db, user_id))
    else:
        opts.update({"excluded": set(), "penalties": {}, "disliked": set()})
    return opts


def current_defaults() -> dict:
    """返回当前生效的默认开关，供实验室页面展示「线上默认配置」。"""
    return {
        "mmr": MMR_ENABLED,
        "mmr_lambda": MMR_LAMBDA,
        "ee": EE_ENABLED,
        "ee_epsilon": EE_EPSILON,
        "proxy": NEW_ITEM_PROXY_ENABLED,
        "dedup": EXPOSURE_DEDUP_ENABLED,
    }
