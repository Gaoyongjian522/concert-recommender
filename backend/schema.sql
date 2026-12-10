-- 演唱会门票个性化推荐系统 —— MySQL 建表语句
-- 字符集 utf8mb4，引擎 InnoDB。
-- 用途：生产环境用 MySQL 时执行本文件建表，再运行 scripts/init_db.py 注入数据。

CREATE DATABASE IF NOT EXISTS concert_rec
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_general_ci;

USE concert_rec;

CREATE TABLE IF NOT EXISTS users (
  id            INT AUTO_INCREMENT PRIMARY KEY,
  username      VARCHAR(64)  NOT NULL UNIQUE,
  password_hash VARCHAR(128) NOT NULL DEFAULT '',
  city          VARCHAR(32)  NOT NULL DEFAULT '',
  created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS concerts (
  id          INT AUTO_INCREMENT PRIMARY KEY,
  title       VARCHAR(128) NOT NULL,
  artist      VARCHAR(64)  NOT NULL,
  city        VARCHAR(32)  NOT NULL,
  venue       VARCHAR(128) NOT NULL DEFAULT '',
  category    VARCHAR(32)  NOT NULL,
  price_tier  VARCHAR(16)  NOT NULL DEFAULT '中',
  start_time  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  description VARCHAR(512) NOT NULL DEFAULT '',
  poster_url  VARCHAR(256) NOT NULL DEFAULT ''
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS concert_tags (
  id         INT AUTO_INCREMENT PRIMARY KEY,
  concert_id INT NOT NULL,
  tag_type   VARCHAR(32) NOT NULL,
  tag_value  VARCHAR(64) NOT NULL,
  INDEX idx_concert (concert_id),
  INDEX idx_tag (tag_type, tag_value)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS ratings (
  id         INT AUTO_INCREMENT PRIMARY KEY,
  user_id    INT NOT NULL,
  concert_id INT NOT NULL,
  score      DOUBLE NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX idx_user (user_id),
  INDEX idx_concert (concert_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS behaviors (
  id             INT AUTO_INCREMENT PRIMARY KEY,
  user_id        INT NOT NULL,
  concert_id     INT NOT NULL,
  behavior_type  VARCHAR(16) NOT NULL,
  created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX idx_user (user_id),
  INDEX idx_concert (concert_id),
  INDEX idx_type (behavior_type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
