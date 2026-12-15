# Windows 上配置 LabFlow 的 MySQL

以下命令在项目根目录的 PowerShell 中执行。需要 MySQL 8.0.23 或更高版本、Python 3.11+。建议使用独立的 `labflow` 库。后端不会创建 MySQL 账号或自动导入历史数据。

## 1. 选定实例并登录

如果本机同时运行 3306 和 3307 两个实例，选一个使用。下面以 3306 为例。若使用 3307，请同时替换所有命令和配置中的端口。

```powershell
mysql -h 127.0.0.1 -P 3306 -u root -p
```

在密码提示处输入所选实例的管理员密码。进入 `mysql>` 后执行以下查询，核对版本、端口和现有库。

```sql
SELECT VERSION(), @@port;
SHOW DATABASES;
```

也可以在数据库管理工具里打开对应连接的查询窗口，执行本页的 SQL。

## 2. 建库并授权

以下命令适用于新库和新账号。把示例中的密码换成你生成的强密码。若已经有专用账号，跳过 CREATE USER，用已有用户名和对应的主机部分执行 GRANT。若已经有同名的其他业务库，换一个新库名并同步修改以下配置。

```sql
CREATE DATABASE labflow CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
CREATE USER 'labflow'@'localhost' IDENTIFIED BY '请在执行前替换为强密码';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, REFERENCES, CREATE TEMPORARY TABLES
ON labflow.* TO 'labflow'@'localhost';
SHOW GRANTS FOR 'labflow'@'localhost';
```

在 MySQL 命令行输入 `exit` 回到 PowerShell。后端使用应用账号即可，预演需要建临时表权限。

## 3. 填写实际连接配置

后端默认读取项目根目录的 `.runtime/mysql.json`。仅当该文件不存在时才需要创建。以下命令不会覆盖已有配置。

```powershell
New-Item -ItemType Directory -Force .runtime | Out-Null
if (!(Test-Path .runtime/mysql.json)) {
    Copy-Item backend/mysql.example.json .runtime/mysql.json
}
notepad .runtime/mysql.json
```

填写后保存。端口是数字，密码与上一步的应用账号一致。不要把密码提交到 Git。

```json
{
  "host": "127.0.0.1",
  "port": 3306,
  "database": "labflow",
  "user": "labflow",
  "password": "换成应用账号密码"
}
```

`backend/mysql.example.json` 仅作示例。环境变量 `LABFLOW_MYSQL_CONFIG` 可以指定其他配置文件。单项变量 `LABFLOW_MYSQL_HOST`、`LABFLOW_MYSQL_PORT`、`LABFLOW_MYSQL_DATABASE`、`LABFLOW_MYSQL_USER`、`LABFLOW_MYSQL_PASSWORD` 优先于文件。

## 4. 验证连接和建表

若尚无虚拟环境，先运行 `python -m venv venv`。已有依赖时可以跳过第一行。

```powershell
.\venv\Scripts\python.exe -m pip install -r backend/requirements.txt
.\venv\Scripts\python.exe backend/run.py --init-db
```

成功时会显示 MySQL 版本、连接地址、已检查的 17 张表和已有批次数。此命令不会启动服务或写入工作站初始数据，可以重复执行。

## 5. 选择初始数据

**全新使用**可直接进入第 6 步。后端首次运行时会初始化设备、默认流程和模拟流程。

**需要本机原有历史时**，先确认目标为刚刚建表、尚未启动工作站的空库。停止后端，在第一次正常启动前只导入一次。以下命令仅适用于本机已生成 `.runtime/LabFlow-history-20261215.sql` 的情况。请勿在其他已有数据的库执行。

```powershell
Push-Location .runtime
try {
    mysql --default-character-set=utf8mb4 -h 127.0.0.1 -P 3306 -u labflow -p labflow -e "source LabFlow-history-20261215.sql"
} finally {
    Pop-Location
}
.\venv\Scripts\python.exe backend/run.py --init-db
```

恢复后应显示 49 个批次。此备份使用生成时的默认工作站绝对路径作为标识。若移动了项目，启动时使用 `--data` 指定原项目的 `.runtime/console` 绝对路径。该备份已包含设备、模板、执行日志和报警，仅保存在本机。

## 6. 启动应用

```powershell
.\venv\Scripts\python.exe backend/run.py
```

保持终端运行。浏览器打开 [状态接口](http://127.0.0.1:8765/api/v1/state) 能看到 JSON 即表示后端已启动。另开一个 PowerShell 终端，在项目根目录运行以下命令。若前端依赖尚未安装，先在 frontend 目录执行 `npm.cmd ci`。

```powershell
Set-Location frontend
npm.cmd run dev
```

打开 [网页操作台](http://127.0.0.1:5173)。使用桌面版时将最后一条命令换成 `npm.cmd run desktop`。

## 常见错误

| 错误 | 检查内容 |
| --- | --- |
| 2003 或 10061 | 确认服务已启动，host 和 port 与选定实例一致 |
| 1045 | 核对应用账号、密码、账号允许的来源主机和实际读取的配置文件 |
| 1049 | 确认在同一个端口对应的实例上建过库 |
| 1044 或 1142 | 检查应用账号对目标库的权限，尤其是建表、外键引用和创建临时表 |
| No module named pymysql | 用启动后端的同一 Python 环境安装 requirements.txt |
