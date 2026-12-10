"""用户接口：注册、登录、查询，以及登录偏好引导的读写。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import models, schemas
from ..database import get_db
from ..preferences import load_pref, pref_summary, save_pref

router = APIRouter(prefix="/api/users", tags=["用户"])


@router.post("/register", response_model=schemas.UserOut)
def register(body: schemas.UserRegister, db: Session = Depends(get_db)):
    if db.query(models.User).filter(models.User.username == body.username).first():
        raise HTTPException(status_code=400, detail="用户名已存在，请直接登录")
    user = models.User(
        username=body.username,
        password_hash=body.password,  # 演示用明文；生产请加盐哈希
        city=body.city,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@router.post("/login", response_model=schemas.UserOut)
def login(body: schemas.UserLogin, db: Session = Depends(get_db)):
    user = db.query(models.User).filter(models.User.username == body.username).first()
    if not user:
        raise HTTPException(status_code=404, detail="还没有这个账号，请先注册")
    # 演示用明文比对；生产请改为哈希校验
    if user.password_hash != body.password:
        raise HTTPException(status_code=401, detail="密码不对，请重新输入")
    return user


@router.get("/{user_id}", response_model=schemas.UserOut)
def get_user(user_id: int, db: Session = Depends(get_db)):
    user = db.get(models.User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    return user


@router.get("/{user_id}/preferences", response_model=schemas.PreferenceOut)
def get_preferences(user_id: int, db: Session = Depends(get_db)):
    """读取该用户上次登录时选的偏好；没选过返回「六项全跳过」的空偏好。"""
    user = db.get(models.User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    pref = load_pref(user)
    updated = getattr(user, "pref_updated_at", None)
    return {
        "user_id": user_id,
        "pref": pref,
        "summary": pref_summary(pref),
        "updated_at": updated.isoformat() if hasattr(updated, "isoformat") else "",
    }


@router.put("/{user_id}/preferences", response_model=schemas.PreferenceOut)
def put_preferences(user_id: int, body: schemas.PreferenceIn, db: Session = Depends(get_db)):
    """
    保存本次登录选择的偏好。前端传来的每一项都带 skipped，
    「全部跳过」会存成空偏好，推荐随即退回原始协同过滤结果。
    """
    user = db.get(models.User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    pref = save_pref(db, user_id, body.pref)
    return {
        "user_id": user_id,
        "pref": pref,
        "summary": pref_summary(pref),
        "updated_at": (user.pref_updated_at.isoformat()
                       if getattr(user, "pref_updated_at", None) else ""),
    }
