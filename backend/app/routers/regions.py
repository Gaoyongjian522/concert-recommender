"""
地区接口：对外提供全国「省级行政区 -> 地级市」数据。

前端的省市两级联动筛选直接使用这份数据，与后端生成器共用 regions.py 中的同一份源，
保证「筛选项」和「实际演出数据」永远一致，不会出现筛了没结果的城市。
"""
from fastapi import APIRouter

from ..data.regions import cities_of, provinces, region_tree

router = APIRouter(prefix="/api/regions", tags=["地区"])


@router.get("")
def list_regions():
    """全部省级行政区及其下辖地级市：[{province, cities: [...]}]。"""
    return region_tree()


@router.get("/provinces")
def list_provinces():
    """仅返回省级行政区名称列表。"""
    return provinces()


@router.get("/{province}/cities")
def list_cities(province: str):
    """返回指定省份下辖的地级市列表。"""
    return cities_of(province)
