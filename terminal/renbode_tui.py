#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Renbode in a terminal: a line-drawn globe, breaking reports, the briefing, reports and conflicts.

Type `renbode`. It runs on this computer and reaches the Renbode server by itself: when nothing
answers on this computer it opens an SSH tunnel to the server it was told about once
(`renbode --server user@address`, kept in ~/.config/renbode/tui.json) and closes it on exit.

Black and white only: it uses the terminal's own two colours with bold, dim and reversed text,
and Braille dots for the globe. The layout follows the size of the terminal.

Keys: Tab or 1 2 3 switch between briefing, reports and conflicts; arrows up and down (or j k)
move; PgUp PgDn scroll the detail; Enter turns the globe to the selected item; arrows left and
right turn the globe; + and - zoom, 0 whole globe; g globe only; l language; v voice; a aircraft;
r rotation; o open the link; p listen to the selected report or the briefing (again: stop); q quit.

Spoken alerts: a sound file the server made is played with the first of mpv, ffplay, pw-play,
paplay or mpg123 that works; otherwise the text is read by the first of spd-say, espeak-ng,
espeak or say that is installed; without any of them the terminal bell rings instead.
`renbode sound` plays every server voice once and says where it stops when nothing is heard.
Needs Python 3.10 or newer and nothing else.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import math
import os
import queue
import re
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import wave
import zlib
from datetime import datetime, timezone
from pathlib import Path

VERSION = "0.7.0"
REFRESH_SECONDS = 30
ALERT_MAX_AGE = 6 * 3600
STALE_NEWS = 15 * 60
STALE_AIRCRAFT = 4 * 60
SERVER_PORT = 8787
LANGS = ["en", "ko", "de", "ja", "fr", "zh", "ru", "es", "pt", "ar"]
LANG_NAMES = {"en": "English", "ko": "한국어", "de": "Deutsch", "ja": "日本語", "fr": "Français", "zh": "中文",
              "ru": "Русский", "es": "Español", "pt": "Português", "ar": "العربية"}

# Text styles. There are no colours: only the terminal's own foreground and background.
NORMAL, BOLD, DIM, REVERSE, BOLD_REVERSE = range(5)
SGR = {NORMAL: "\x1b[0m", BOLD: "\x1b[0;1m", DIM: "\x1b[0;2m", REVERSE: "\x1b[0;7m", BOLD_REVERSE: "\x1b[0;1;7m"}

TEXT = {
    "en": {
        "briefing": "Briefing", "reports": "Reports", "conflicts": "Conflicts", "breaking": "Breaking", "events": "Events",
        "aircraft": "Aircraft", "live": "live", "connecting": "connecting…", "offline": "no connection", "stale": "out of date",
        "status": "Status", "sources": "Sources", "server": "Server", "centre": "Centre", "detail": "Detail", "voice": "Voice",
        "language": "Language", "on": "on", "off": "off", "no_engine": "no speech program", "lost": "signal lost",
        "support": "Support", "place": "Where", "updated": "Updated", "original": "Original", "all": "All headlines",
        "outlets": "Reported by {n} outlets.", "outlet_word": "outlets", "new_briefing": "New briefing.",
        "none": "No reports yet.", "loading": "Loading…", "min": "{n} min ago", "hour": "{n} h ago", "day": "{n} d ago",
        "auto": "auto", "more": "{n} more", "rotation": "Rotation",
        "ask_server": "SSH address of the Renbode server (for example user@192.168.0.10): ",
        "ssh_asks": "The server has a question before it lets this computer in. Answer it below.",
        "web_open": "Web page: {url}   (stays open while this runs; Ctrl+C ends it)",
        "no_server": "No server is set. Run: renbode --server user@address",
        "ssh_failed": "The server could not be reached over SSH:",
        "kind_auto": "auto", "kind_f1": "female", "kind_m1": "male", "kind_gemini": "Gemini", "kind_device": "device", "no_player": "no player program",
        "sound_fetch": "sound file not received", "sound_play": "{name} could not play it",
        "no_sound": "no sound file yet",
        "help": "Tab 1 2 3 view  ↑↓ move  PgUp PgDn scroll  Enter go  ←→ turn  +/- zoom  g globe  l language  v voice  s speaker  a aircraft  r rotate  o open  q quit",
    },
    "ko": {
        "briefing": "브리핑", "reports": "보도", "conflicts": "분쟁", "breaking": "속보", "events": "사건",
        "aircraft": "군용기", "live": "실시간", "connecting": "연결 중…", "offline": "연결 끊김", "stale": "갱신 지연",
        "status": "상태", "sources": "출처", "server": "서버", "centre": "중심", "detail": "상세", "voice": "음성",
        "language": "언어", "on": "켜짐", "off": "꺼짐", "no_engine": "음성 프로그램 없음", "lost": "신호 끊김",
        "support": "뒷받침", "place": "지역", "updated": "갱신", "original": "원문", "all": "전체 보도",
        "outlets": "{n}개 언론사 보도.", "outlet_word": "언론사", "new_briefing": "새 브리핑.",
        "none": "아직 보도가 없습니다.", "loading": "불러오는 중…", "min": "{n}분 전", "hour": "{n}시간 전", "day": "{n}일 전",
        "auto": "자동", "more": "{n}건 더", "rotation": "회전",
        "ask_server": "Renbode 서버의 SSH 주소 (예: user@192.168.0.10): ",
        "ssh_asks": "서버가 이 컴퓨터를 들이기 전에 확인할 것이 있습니다. 아래 물음에 답하세요.",
        "web_open": "웹 화면: {url}   (이 명령이 떠 있는 동안 열립니다. 끝내려면 Ctrl+C)",
        "no_server": "서버가 지정되지 않았습니다. 실행: renbode --server 사용자@주소",
        "ssh_failed": "SSH로 서버에 닿지 못했습니다:",
        "kind_auto": "자동", "kind_f1": "여성", "kind_m1": "남성", "kind_gemini": "Gemini", "kind_device": "기기", "no_player": "재생 프로그램 없음",
        "sound_fetch": "음성 파일을 받지 못함", "sound_play": "{name} 재생 실패",
        "no_sound": "음성 파일이 아직 없음",
        "help": "Tab 1 2 3 화면  ↑↓ 이동  PgUp PgDn 넘기기  Enter 이동  ←→ 돌리기  +/- 확대  g 지구본  l 언어  v 음성  s 목소리  a 군용기  r 회전  o 열기  q 종료",
    },
    "de": {
        "briefing": "Briefing", "reports": "Meldungen", "conflicts": "Konflikte", "breaking": "Eilmeldung", "events": "Ereignisse",
        "aircraft": "Flugzeuge", "live": "live", "connecting": "Verbindung…", "offline": "keine Verbindung", "stale": "veraltet",
        "status": "Status", "sources": "Quellen", "server": "Server", "centre": "Mitte", "detail": "Details", "voice": "Stimme",
        "language": "Sprache", "on": "an", "off": "aus", "no_engine": "kein Sprachprogramm", "lost": "Signal verloren",
        "support": "Beleglage", "place": "Ort", "updated": "Aktualisiert", "original": "Original", "all": "Alle Meldungen",
        "outlets": "{n} Redaktionen berichten.", "outlet_word": "Redaktionen", "new_briefing": "Neues Briefing.",
        "none": "Noch keine Meldungen.", "loading": "Wird geladen…", "min": "vor {n} Min.", "hour": "vor {n} Std.", "day": "vor {n} T.",
        "auto": "auto", "more": "{n} weitere", "rotation": "Drehung",
        "ask_server": "SSH-Adresse des Renbode-Servers (zum Beispiel user@192.168.0.10): ",
        "ssh_asks": "Der Server hat eine Frage, bevor er diesen Rechner hereinlässt. Bitte unten antworten.",
        "web_open": "Webseite: {url}   (offen, solange dies läuft; Strg+C beendet)",
        "no_server": "Kein Server festgelegt. Starten mit: renbode --server user@adresse",
        "ssh_failed": "Der Server war über SSH nicht erreichbar:",
        "kind_auto": "automatisch", "kind_f1": "weiblich", "kind_m1": "männlich", "kind_gemini": "Gemini", "kind_device": "Gerät", "no_player": "kein Abspielprogramm",
        "sound_fetch": "Tondatei nicht erhalten", "sound_play": "{name} konnte sie nicht abspielen",
        "no_sound": "noch keine Tondatei",
        "help": "Tab 1 2 3 Ansicht  ↑↓ bewegen  Bild↑↓ blättern  Enter hin  ←→ drehen  +/- Zoom  g Globus  l Sprache  v Stimme  s Sprecher  a Flugzeuge  r Drehung  o öffnen  q Ende",
    },
    "ja": {
        "briefing": "ブリーフィング", "reports": "報道", "conflicts": "紛争", "breaking": "速報", "events": "事案",
        "aircraft": "軍用機", "live": "ライブ", "connecting": "接続中…", "offline": "接続なし", "stale": "更新遅延",
        "status": "状態", "sources": "出典", "server": "サーバー", "centre": "中心", "detail": "詳細", "voice": "音声",
        "language": "言語", "on": "オン", "off": "オフ", "no_engine": "音声プログラムなし", "lost": "信号途絶",
        "support": "裏付け", "place": "地域", "updated": "更新", "original": "原文", "all": "すべての報道",
        "outlets": "{n}社が報道。", "outlet_word": "社", "new_briefing": "新しいブリーフィングです。",
        "none": "まだ報道はありません。", "loading": "読み込み中…", "min": "{n}分前", "hour": "{n}時間前", "day": "{n}日前",
        "auto": "自動", "more": "あと{n}件", "rotation": "回転",
        "ask_server": "RenbodeサーバーのSSHアドレス (例: user@192.168.0.10): ",
        "ssh_asks": "サーバーがこのコンピューターを受け入れる前に確認があります。下の質問に答えてください。",
        "web_open": "ウェブ画面: {url}   (このコマンドの実行中だけ開きます。Ctrl+C で終了)",
        "no_server": "サーバーが設定されていません。実行: renbode --server user@address",
        "ssh_failed": "SSHでサーバーに接続できませんでした:",
        "kind_auto": "自動", "kind_f1": "女性", "kind_m1": "男性", "kind_gemini": "Gemini", "kind_device": "端末", "no_player": "再生プログラムなし",
        "sound_fetch": "音声ファイルを取得できず", "sound_play": "{name} で再生できず",
        "no_sound": "音声ファイルはまだありません",
        "help": "Tab 1 2 3 画面  ↑↓ 移動  PgUp PgDn 送り  Enter 移動  ←→ 回す  +/- 拡大  g 地球儀  l 言語  v 音声  s 話者  a 軍用機  r 回転  o 開く  q 終了",
    },
    "fr": {
        "briefing": "Briefing", "reports": "Dépêches", "conflicts": "Conflits", "breaking": "Dernière minute", "events": "Événements",
        "aircraft": "Aéronefs", "live": "en direct", "connecting": "connexion…", "offline": "pas de connexion", "stale": "données anciennes",
        "status": "État", "sources": "Sources", "server": "Serveur", "centre": "Centre", "detail": "Détail", "voice": "Voix",
        "language": "Langue", "on": "activée", "off": "coupée", "no_engine": "aucun programme vocal", "lost": "signal perdu",
        "support": "Appui", "place": "Lieu", "updated": "Mis à jour", "original": "Original", "all": "Tous les articles",
        "outlets": "Rapporté par {n} rédactions.", "outlet_word": "rédactions", "new_briefing": "Nouveau briefing.",
        "none": "Aucune dépêche pour l'instant.", "loading": "Chargement…", "min": "il y a {n} min", "hour": "il y a {n} h", "day": "il y a {n} j",
        "auto": "auto", "more": "{n} de plus", "rotation": "Rotation",
        "ask_server": "Adresse SSH du serveur Renbode (par exemple user@192.168.0.10) : ",
        "ssh_asks": "Le serveur a une question avant de laisser entrer cet ordinateur. Répondez ci-dessous.",
        "web_open": "Page web : {url}   (ouverte tant que ceci tourne ; Ctrl+C pour arrêter)",
        "no_server": "Aucun serveur défini. Lancez : renbode --server user@adresse",
        "ssh_failed": "Le serveur n'a pas pu être joint par SSH :",
        "kind_auto": "auto", "kind_f1": "féminine", "kind_m1": "masculine", "kind_gemini": "Gemini", "kind_device": "appareil", "no_player": "aucun lecteur audio",
        "sound_fetch": "fichier son non reçu", "sound_play": "{name} n'a pas pu le lire",
        "no_sound": "pas encore de fichier son",
        "help": "Tab 1 2 3 vue  ↑↓ bouger  PgUp PgDn défiler  Entrée aller  ←→ tourner  +/- zoom  g globe  l langue  v voix  s locuteur  a aéronefs  r rotation  o ouvrir  q quitter",
    },
    "zh": {
        "briefing": "简报", "reports": "报道", "conflicts": "冲突", "breaking": "突发", "events": "事件",
        "aircraft": "军机", "live": "实时", "connecting": "连接中…", "offline": "无连接", "stale": "数据过期",
        "status": "状态", "sources": "来源", "server": "服务器", "centre": "中心", "detail": "详情", "voice": "语音",
        "language": "语言", "on": "开", "off": "关", "no_engine": "没有语音程序", "lost": "信号中断",
        "support": "佐证", "place": "地区", "updated": "更新", "original": "原文", "all": "全部报道",
        "outlets": "{n}家媒体报道。", "outlet_word": "家媒体", "new_briefing": "新简报。",
        "none": "暂无报道。", "loading": "加载中…", "min": "{n}分钟前", "hour": "{n}小时前", "day": "{n}天前",
        "auto": "自动", "more": "还有{n}条", "rotation": "旋转",
        "ask_server": "Renbode 服务器的 SSH 地址（例如 user@192.168.0.10）：",
        "ssh_asks": "服务器在接受这台电脑之前需要确认。请回答下面的提问。",
        "web_open": "网页：{url}   （此命令运行期间可用，按 Ctrl+C 结束）",
        "no_server": "尚未设置服务器。运行：renbode --server user@address",
        "ssh_failed": "无法通过 SSH 连接服务器：",
        "kind_auto": "自动", "kind_f1": "女声", "kind_m1": "男声", "kind_gemini": "Gemini", "kind_device": "本机", "no_player": "没有播放程序",
        "sound_fetch": "未收到声音文件", "sound_play": "{name} 无法播放",
        "no_sound": "还没有声音文件",
        "help": "Tab 1 2 3 画面  ↑↓ 移动  PgUp PgDn 翻页  Enter 前往  ←→ 转动  +/- 缩放  g 地球  l 语言  v 语音  s 发音人  a 军机  r 旋转  o 打开  q 退出",
    },
    "ru": {
        "briefing": "Сводка", "reports": "Сообщения", "conflicts": "Конфликты", "breaking": "Срочно", "events": "События",
        "aircraft": "Авиация", "live": "эфир", "connecting": "соединение…", "offline": "нет связи", "stale": "данные устарели",
        "status": "Состояние", "sources": "Источники", "server": "Сервер", "centre": "Центр", "detail": "Подробности", "voice": "Голос",
        "language": "Язык", "on": "вкл.", "off": "выкл.", "no_engine": "нет программы речи", "lost": "сигнал потерян",
        "support": "Подтверждённость", "place": "Где", "updated": "Обновлено", "original": "Оригинал", "all": "Все материалы",
        "outlets": "Сообщают редакции: {n}.", "outlet_word": "редакций", "new_briefing": "Новая сводка.",
        "none": "Сообщений пока нет.", "loading": "Загрузка…", "min": "{n} мин назад", "hour": "{n} ч назад", "day": "{n} дн. назад",
        "auto": "авто", "more": "ещё {n}", "rotation": "Вращение",
        "ask_server": "SSH-адрес сервера Renbode (например, user@192.168.0.10): ",
        "ssh_asks": "Сервер задаёт вопрос, прежде чем впустить этот компьютер. Ответьте ниже.",
        "web_open": "Веб-страница: {url}   (открыта, пока это работает; Ctrl+C — выход)",
        "no_server": "Сервер не задан. Запустите: renbode --server user@address",
        "ssh_failed": "Не удалось связаться с сервером по SSH:",
        "kind_auto": "авто", "kind_f1": "женский", "kind_m1": "мужской", "kind_gemini": "Gemini", "kind_device": "устройство", "no_player": "нет программы воспроизведения",
        "sound_fetch": "звуковой файл не получен", "sound_play": "{name} не смог воспроизвести",
        "no_sound": "звукового файла пока нет",
        "help": "Tab 1 2 3 вид  ↑↓ движение  PgUp PgDn листать  Enter перейти  ←→ повернуть  +/- масштаб  g шар  l язык  v голос  s диктор  a авиация  r вращение  o открыть  q выход",
    },
    "es": {
        "briefing": "Resumen", "reports": "Informes", "conflicts": "Conflictos", "breaking": "Última hora", "events": "Sucesos",
        "aircraft": "Aeronaves", "live": "en vivo", "connecting": "conectando…", "offline": "sin conexión", "stale": "datos antiguos",
        "status": "Estado", "sources": "Fuentes", "server": "Servidor", "centre": "Centro", "detail": "Detalle", "voice": "Voz",
        "language": "Idioma", "on": "activada", "off": "apagada", "no_engine": "sin programa de voz", "lost": "señal perdida",
        "support": "Respaldo", "place": "Lugar", "updated": "Actualizado", "original": "Original", "all": "Todos los titulares",
        "outlets": "Lo informan {n} medios.", "outlet_word": "medios", "new_briefing": "Nuevo resumen.",
        "none": "Aún no hay informes.", "loading": "Cargando…", "min": "hace {n} min", "hour": "hace {n} h", "day": "hace {n} d",
        "auto": "auto", "more": "{n} más", "rotation": "Rotación",
        "ask_server": "Dirección SSH del servidor Renbode (por ejemplo user@192.168.0.10): ",
        "ssh_asks": "El servidor tiene una pregunta antes de dejar entrar a este equipo. Responda abajo.",
        "web_open": "Página web: {url}   (abierta mientras esto se ejecuta; Ctrl+C para terminar)",
        "no_server": "No hay servidor definido. Ejecute: renbode --server user@direccion",
        "ssh_failed": "No se pudo llegar al servidor por SSH:",
        "kind_auto": "auto", "kind_f1": "femenina", "kind_m1": "masculina", "kind_gemini": "Gemini", "kind_device": "dispositivo", "no_player": "sin reproductor",
        "sound_fetch": "archivo de sonido no recibido", "sound_play": "{name} no pudo reproducirlo",
        "no_sound": "aún no hay archivo de sonido",
        "help": "Tab 1 2 3 vista  ↑↓ mover  PgUp PgDn pasar  Enter ir  ←→ girar  +/- zoom  g globo  l idioma  v voz  s locutor  a aeronaves  r rotación  o abrir  q salir",
    },
    "pt": {
        "briefing": "Resumo", "reports": "Relatos", "conflicts": "Conflitos", "breaking": "Urgente", "events": "Eventos",
        "aircraft": "Aeronaves", "live": "ao vivo", "connecting": "conectando…", "offline": "sem conexão", "stale": "dados antigos",
        "status": "Estado", "sources": "Fontes", "server": "Servidor", "centre": "Centro", "detail": "Detalhe", "voice": "Voz",
        "language": "Idioma", "on": "ligada", "off": "desligada", "no_engine": "sem programa de voz", "lost": "sinal perdido",
        "support": "Respaldo", "place": "Local", "updated": "Atualizado", "original": "Original", "all": "Todas as manchetes",
        "outlets": "Noticiado por {n} veículos.", "outlet_word": "veículos", "new_briefing": "Novo resumo.",
        "none": "Ainda não há relatos.", "loading": "Carregando…", "min": "há {n} min", "hour": "há {n} h", "day": "há {n} d",
        "auto": "auto", "more": "mais {n}", "rotation": "Rotação",
        "ask_server": "Endereço SSH do servidor Renbode (por exemplo user@192.168.0.10): ",
        "ssh_asks": "O servidor tem uma pergunta antes de deixar este computador entrar. Responda abaixo.",
        "web_open": "Página web: {url}   (aberta enquanto isto estiver a correr; Ctrl+C termina)",
        "no_server": "Nenhum servidor definido. Execute: renbode --server user@endereco",
        "ssh_failed": "Não foi possível alcançar o servidor por SSH:",
        "kind_auto": "auto", "kind_f1": "feminina", "kind_m1": "masculina", "kind_gemini": "Gemini", "kind_device": "dispositivo", "no_player": "sem reprodutor",
        "sound_fetch": "ficheiro de som não recebido", "sound_play": "{name} não conseguiu reproduzir",
        "no_sound": "ainda sem ficheiro de som",
        "help": "Tab 1 2 3 tela  ↑↓ mover  PgUp PgDn rolar  Enter ir  ←→ girar  +/- zoom  g globo  l idioma  v voz  s locutor  a aeronaves  r rotação  o abrir  q sair",
    },
    "ar": {
        "briefing": "الموجز", "reports": "التقارير", "conflicts": "النزاعات", "breaking": "عاجل", "events": "الأحداث",
        "aircraft": "الطائرات", "live": "مباشر", "connecting": "جارٍ الاتصال…", "offline": "لا اتصال", "stale": "بيانات قديمة",
        "status": "الحالة", "sources": "المصادر", "server": "الخادم", "centre": "المركز", "detail": "التفاصيل", "voice": "الصوت",
        "language": "اللغة", "on": "يعمل", "off": "متوقف", "no_engine": "لا يوجد برنامج نطق", "lost": "انقطعت الإشارة",
        "support": "السند", "place": "المكان", "updated": "التحديث", "original": "الأصل", "all": "كل العناوين",
        "outlets": "أوردته {n} وسائل إعلام.", "outlet_word": "وسائل إعلام", "new_briefing": "إحاطة جديدة.",
        "none": "لا توجد تقارير بعد.", "loading": "جارٍ التحميل…", "min": "قبل {n} د", "hour": "قبل {n} س", "day": "قبل {n} ي",
        "auto": "تلقائي", "more": "{n} أخرى", "rotation": "الدوران",
        "ask_server": "عنوان SSH لخادم Renbode (مثال: user@192.168.0.10): ",
        "ssh_asks": "لدى الخادم سؤال قبل أن يسمح لهذا الحاسوب بالدخول. أجب في الأسفل.",
        "web_open": "صفحة الويب: {url}   (تبقى مفتوحة ما دام هذا يعمل؛ Ctrl+C للإنهاء)",
        "no_server": "لم يُحدَّد خادم. شغّل: renbode --server user@address",
        "ssh_failed": "تعذّر الوصول إلى الخادم عبر SSH:",
        "kind_auto": "تلقائي", "kind_f1": "أنثوي", "kind_m1": "ذكوري", "kind_gemini": "Gemini", "kind_device": "الجهاز", "no_player": "لا يوجد برنامج تشغيل",
        "sound_fetch": "لم يصل ملف الصوت", "sound_play": "تعذّر التشغيل بواسطة {name}",
        "no_sound": "لا يوجد ملف صوتي بعد",
        "help": "Tab 1 2 3 view  ↑↓ move  PgUp PgDn scroll  Enter go  ←→ turn  +/- zoom  g globe  l language  v voice  s القارئ  a aircraft  r rotate  o open  q quit",
    },
}

RAD = math.pi / 180
ARROWS = "↑↗→↘↓↙←↖"
PRIORITY_MARK = {"high": "●", "medium": "◐", "low": "○"}

# Coasts and borders of the world (Natural Earth 1:110m), packed by web/scripts/make-terminal-lines.mjs.
COAST = (
    "c-kzS2Xs|s_P3v#LMo8ZA%Q>=dT-LZAR<`6ioHAb(V5X19mg`3vFq5o;s|0FP<lst?<JIw00}iDKthuHd^zX;u~yb%WpNMpocDeA{<VGL_<7c>"
    "iiX5f>ITa_Z!OYBJzTNKqn6s59yBD2cm|NgFOfeAze-PMpYOTB56$yE^Ih#SPg!Kt)n>EC_EdY;)-"
    "<Qc3JaX;DK{A5H&43NN|#yb4<7Wt)Taf<ebjsx39+Pdzye!PWwA5;-"
    "Dy_XjAG;2XHy!o%BGw!!Y=o_%N73YIpfIULe|=bGAD4{tu|z#^G#zU`;FsEn^R#jdDh_*7x|kXnC}AraGe#db+@P8=i4rDxf|T*GE1CgJ?7Yos"
    "di?Tu+^@-"
    "YPIvMa;Jw~V!oxWH<eR%Vwa6s?bU2_EG4$1A;T%K55IaPJFUydZuW%nY_JQ9Y|0y!I@wgFTj6$3S&u@a?yw=pJZ`DGt;=qY`@6Bsus7dY>P#E6"
    "$O^x=$p879pSsnRZm`JB>YVWE_1WuAtDR*del?2%yHe~Zmf4Ry2e8fynQc3MH0mOM@dsP5#ugm55Bu!JGCQ%>mh3i%2?A{QXQ98E;YHkQH<D<;"
    "GoJBv%ROZ;7TAxCrgFyStT3KEW-!TQ4x2`qefZ2f_`z3*qcK}-6+V+v$Fs@{Xv74ny_)@wqb)a)%Jrl&krTeaey`@BT}Y(?Z?V_jd}ULbamw-R"
    "bv&nqA>PhRJ93HbS?P7uVGvK-"
    "k&|A|i(X8%J?Tp~svXMJ4&fsoVX>q6+Rn_iJ!|a6$L{lUS322Y%(fGso5`of5}{uVJQ|t95kF&t_i)Z@=)m8};$6yokB)pzQ!Zq?m(Z9-"
    "bY&!Goys@<n+vJKbe|xNHniaHocBYvS<G(#!%1%=ffrfpUtH&Oj#?*@%2lLuA4`3Jo_u5nhLX)ci05*Wxq>6!!73jnkzd&C$E5K#)s{J!>!`=a"
    ">{Y*XD3^0N)pp@d-f<AG+MYxn<ZoQezd7ZdZ1E-DaI)*2%`xFaU*IwxW1;!Z@K)w|52Lx5tEt6<yiSGhP~r=$vli?9%~g(Kb-"
    "42fI@`Zm;)k{%-*tZBcOG<$uR6~^Tj4Kmv%&?wYMIabqwn~pJN?D;zUn)iv@?_J!gODy0khfS9qe*68~rB*-pe-sN2L#N){}l~7N2-"
    "AZ~87@I*yiHz}+?b_A_SLn=k0fpBY78MpEtw=6V$`IF`S04_m#Sy?(+d8uJ~6-"
    "pyGj(2N_|=M(&47CZfwa;yE`Ry^wsoN_eFe2c!^%!7=eE93aa=Xk~kdC46v@_AM`vF5X%bJ$_*w=Lg!DW$e!mx;XT@9uJ@d0uax&-"
    "sJbc*+ho<X$6u5T4(eKI0Z2_6cA0YlC(FlIPgO1l}c?>sarX&a)-&*oqlG%R2u@9q!=IB=Eb#*yF#QZ;s3S#2vonOsAVbl~?g2<GI;t-"
    "?GdF_67dK7BdOz?>?I`-Rb80t9#t+HcQ;^dCz#n(ZW3%R;l-#X_@8jcc)(qpM}3KF^yv;aloi&{io~w&{MwZDh~^LP2-Gpi6NOr<j|EqG-"
    "m+EyoRG*&j&TtGnI5otWBYC%rq)(%rVbeXe_lzrpRQ@+Kg$o<R@G4nQi&XTqaxKKJ|H<@sp)~ZWbSz#%ybGz;sT8wJZ3u%kIL|D10A<E&u;#XB"
    "5^)gZqH(Q7DK)0^RrB*<=h|_zxQOxUaa<*~U<81}SXc|8VA8_9mWOx{*L3XZ)U(CQ<0S#`3N)yzOZVtVJSU>>t*oEzN09)TSJBr>os!5{GO-"
    "90?@y(C#tKSGv=OOyotI(VNb^Ne0)DXKVJGz_q(ax7cj87n(q!8LUD_aojS`m_+Yg%UV1}o`vr5evkT-joE4&%5BdxR5^h2X7W~E-"
    "R3u0n{&~Y<k^QZyYq>i=x!>nnni2cv!3%l#D13nSF_I|cljvA4&jI|Qsvv6^K%-phD5%i!u!~5W45`-"
    "L*8exPn*htXo)?In!w9jUTpCiCGIufQ6BVuTXH!q`7g;NFlEb%7SD3b7d-AnA%;5KMGG#V(pHQvPHnK-"
    "Mb2}I!^vg@N6j<O>nN}bO}U)|9`JWZkxp$^o5f<cImOLZIp6v;Vmt-moqg+4<G6^fd|?yb@w|hLrNkBtCWozNa3zDdo6i|cKdvF0E>wBkLK`q}"
    "-$P9wV6Ts|-"
    "y}AAF^P<3pOfA19X4Two%z(&KH?gK4*GY`dJR2D<x+CEfzgy(k1h71F8w*=#SAzwBJ*b2k;htJW}~&);%pjo4+||}hu5&fo0;TjH+qZ(eonD(^"
    "0l8*;Q?oRxv%=X9l70G_?M-"
    "Yy4*kUhcB_o_7pmdPu=TGpEZ+sFXuJB^&Xa*MxG_nc66{mFW8+NGP%#5JZN`fIOx9UDZe+HVT@reF|4CD`^+Jm9z4sf6xf+vW^=dQ=xsJbX~ug"
    "FW{S1=#cWoa?-"
    ")ycH`<s^Hs>bm@`E|tLl+(q4tN)1xsJPOPfVm4zq`=OSmX^{K{f69o)0Z?zJJi16dLV5levLv7jVS;oa{>;^Id27x^XP_S|aqI7ah2R;5^1`nA"
    "?0RV_3^DK0^OPT~0gAY34b}N=LcXTP*Q$8<9f$HJJ@>A(4Dv_Zoh7hp^Nx?6wPQ&EkZes6|V<QfdmTx1DdXl+)IY>~Sm`ZOb-qG==MJNh{;Hl@"
    "`2c6Dn*&8jIGK)?4RkZ?Fpo%we)QoG_CQt<NqmAd$xWiDC!WoQj(`V=MOBgN@$7wh*JF^TLLP&EMdtQt7Q6^nSMbtcOi;w*Pjvu*Hh#23OmOru"
    "L>I9T>^QT*Giaa}eVrX*42#>zB>1BaJ^%WjgC!>IQ#^mKf(&@3GoaTd{#o42+if7whp7w{bI>G>z=_SC;uB<^I`QxPe^m=8V~Fuq}CZ=8kQzW<"
    "JbzhY(cSSx#oXGuY@Ew|Il+9Lg^Dy4y=k<4QAl)$?BHUSlosQqQ^4t~_oAlRe|}UdC`z__*c_zec6cQjZ}vri0}^Vhn3+%@Nvhmr<_>&*>$Mq#"
    "db|f!xJ$*SXPswBQxi`Dc1^J^LKbXZD~yv%H&YsmmRlvMx(^+@1Nh!}uHBc$}mDN^P2P&`ECaeYSeSZ@j^seqj=GY(s+Mh@mBGD6<wfY+IQ50&"
    "$F`*eTBU4o8tq9cuH!&hqAC*<>7R+~jXw?^)k9jTriKgXLCuDfd(D`(*Pf=S`$G4f)ruC$mP9#a$$@#l{p7&(o}O3P=5#<6g#mA7{UhneS+4cx"
    "eq@3aa$GHT66~E|-zP81*e%vB)lrq7%dDw<ntQF7@~;aV#Z`|I(T#sq}sd9Loj#n>418LXSusy@S0MNoNP=-"
    "N|`VBIRzU)ZZzz%0g4!Y8{XHzn}vUp@B=h(E_jXM|*hEg&uQb^o%c4<{VErAw(s4-f4jw-RWP<w+=;qM;tL6@l157mC+1#MN7QTR7M!E$!^S|G"
    "3y=8AQDK4Z1r)6a+CGBg0}oZ6Eex+(eTXmBt25)Wt{O7a>+84ucGI@%xr$J9k1A&Vsl91v;1qDE%2akTIpfC(~-"
    "X1KpifnzzAC{^Ry}4wX1c;Aa=RfJpXPBe)5cu*_ms}ViX;@mjVZJ!hn4yvgXhe^@D3a$6@bco3Wg5gHfL{i%E7R2@l;;FDJZ{Qf~~Zr`z4*d7r"
    "TZhs~x9S)?;|$&Q42oHLD5o04bL^X~Mh`#oier#x&OV#(x`xx|w~I_XqcKg2%?L~YASlSp5ZnRw1J_gdje8*;`(tm(GNB$C59GdN{DOBatytoD"
    "qnj3tp&x>IEmBNsoJm_&um+2?uBTVV`&#!_Zus*Ix<bx2_0q8}3@9I?!^HO#jj@g$N)GK~qkdd2+r8ehgaliB4GPlerfsTtfxI!Ux%`oBgasIU"
    "VE{ML<r>MqyVloGpgJ-PIzE{_qj_MV0-ZNn5>Qs6cG%PUyrO?+Vjw;B_!XLs-"
    "6%U~~<!(T0TfL(amj=X8H4VmLgD}2>sPI0eqdDPSPr!%*6FD)pvDbKjlInMK8XL&K}{mNOs<2FC>fQQ}U9j@_!8-"
    "2xX&M|>W7Wk2S{lR@+=|M|O=K;EM8(G{-AO1-S-D%G&45Sea7(-"
    "65ru1Y0ubJ;Y(^=(i7ub^kiS4!rAG^aPLb(H}M=lG@<tdN*y<M4O6QD2C>_}Vsa|M0Kr59I_z=fRh3c7{(VH{Z;w=*lO#~9kOM19X<4_NFkHsV"
    "pw_@GVLYCE2_Kd;h({d8wMaN2clCXSyR#PhagmOc2w4m@T{`qGPEh~+7|(1h;X72azq^XSA4RQM4W@IFVqn9X*gKHn1Tm?A&qq<4|bX7;;~bB?"
    "3b=SkxO^1YwargC&{ag#wDcSy)h4|zMKmV3tO9(B46*=2pEc-|u>QH$0@=~BOCz0EH3b5Ht-"
    "A9_7sde(V9z{@UkhbKJb78983APS6Sk&SEiS9>PekYEp<v_6m9jr&dGd($cPObv^=lGkm+RQofUbS5x?6}ICY0{y8W-"
    "+0P6I@6O(ZY6;<T2W*l+S40t&i%IH4|TC!m}ZI3nnMir*<&YuHlA{`Xi5VX+LsSK=K<q6Y>~T-<FG?HVk;Vu%;i+smPQnq!Q7e-"
    "UyFKdw?2y<Mnf_<XIDP639G}})Rgya%6<oM&Tee5F&$}1zBh6a{VA~?kI;wr?aDTu=0^I{hMwH-g|uTB-"
    "*^cZay75`XKrLHcRQRqT*MV5F_m`QO%7kP#Cnk<{v+~+<Jf2d^L)!S-"
    "e94_qhtBaQYZ1d32d?!ANouUf4`JN)}|Xv?Z{BtP{LxbqzUsJLlL)eBj>%5Jo__}9~?k;2J)MOX%g9QKUVmxWx@(CW3M04kfsb}Bi*<$ay6Gw>"
    "1QtSNzQr^*~}$2T%$)=>LU#2ef!gkR<w=e`wIKLH}bk8=*>s=B5EUEG>KMpW0jW@t=ZQznaFUiXABKUiX5^5EBwlz9L#=OGTR~_^C6bF)p-"
    "u|5g!RPxm+Hk85wlvYP#`<{piYY-ZqgV_T_T!;3>y5jS&=i5j}{d7b`-<a39Cr<Y=bQj`hSdi{(ys0%yICA89}dRqmiRKiP}FFq}t-"
    "VF^7*jMOHZOln1v7*DbL>CH@{X3~+H>BzAV74P$LkC@LXGgx24m7CByq6b*-<?Qx|YkbRmE21l%VZKjt+IKkYMC#L%g#kw7iyB-yEON>wZ1k&0"
    "iM1HV7EbsD5x!)#U0CQcxA{+g@iTUK3xDEEHanFJ7IVOh$>eKJJJTEaHywE~c7a#1%vzCYz7wg>a!xscZI=1FPf*|sGzja;JdQb^6n<o~PZF^9"
    "p>(1%Lm~xk2oQE8*xf(RI@Rn9)2$Wx)N&U&f+H3=n!1q^momvuLtJ^*YCj8m<yXcs-5j1UP>(zDv1z<+sjJMPA+7n3N9@c-"
    "m%Gg<myNo$>C<lUDHEB<Y6tRzT_`k_?H;nwkv5_zI>X79dAGBD$R+M}lYe$3mC;|_Y-"
    "_%7tN*YL`<?Gger_x~e1u|4eb7l(xz!)+z!tA?t$DugeZhM9kq<k`-"
    "Hv3dZ?nR^bmtYWWB~DW<zpH%jeqhzcQZXy<zC}O%U$XZ#`v~B`UKJFUTb-s<5^-"
    "W3%%2`2JG_=(|F!>u8Y>=_h`Ozql0`V+Q3gKwL6Qwl_H1Ig9kb9TfA*7-"
    "}$Sbc+UU0*;~BVhurHNANLji?rR3C|Afn2q%N`>|M2%v4<hUz_0S&lB$m4TjYD3|RpjswPB?<w$mRjs(wbgO<a+a+>Q3(oloW5`WiMiUs21Nwo"
    "&nnG$P({limkcV7Cd3K|MrAGy3Rfn8DWJh-0wHOXM`<2>LOpV4gay+)wW`(DLm*bpY)Vpd)Q}9W0Jbmo_uCEKCuqZc-pT#;Ujk7xR>y<&G?@wy"
    "lDqM^aI-w^q4t5WYbW^oo81*Fv1kGxW|nSbE@xq(w&w&-"
    "Fg1tIV=6x6>he_t(fUJ*II0UcQ}#p&he0mEO&`@S!*u$*Px<_#<IsV{@D&J_oyW<^LlewV2MR;b-"
    "BlV(%Eitmb=vgyYY;%9CJMDg+%V;B`@YG%YE4rzw~;3v^94+n&T#6beVCy5nXGgv%HjfX7akn+~Qs<ZAuf`bKD$WHJi;&WTj21wiUN>);Pv+6="
    "_@(c9L5;;b1<o((i1_Yi{u?kGj@0Qs~7(hcm;d-"
    "#dbSjOCyWxts^Mo8_i5n)N)uC&aRcIX=dA@1+Bu5yR80wK>gsjVhbcm75&NEp+F&8QelMW_lrA$l-"
    "61Y`W8w^R#9n?U}|=Tk?T_qA5?aH{^=9Qj7E4#BLAxG{3r!STCR#FY||Q)Lg4CCk(3fNRHc)tv*8?db7k_W@bE>)`GKs?*hlL%Zq5r-"
    "&o@_&UBhdY&Ys@GigW{{$Y{(UFb$v_`UH2SYr%FY{+k}@Z%7(tPB;ZK|E<k-nTmo?8@toWSw`j&-"
    "(n=N_T~5{4)MwZ@%{rry3}qYkgB4N#i~bS50<2AKQS#7Wj<ScH|0%kjWt*V1rjO*em(bB>v<L9CU*_J!i4GXeXxIo%_k<BBGX?!2`lh2k?#c*="
    "BcMqzOG~#TRThjooH)Q>gq*;9eeO5Z8s8UY=vv6ZWhhnd3~BJCe2bWvz8t=46(HNaSnJ*ob*fWPw9@*Z#y&<rc?r(tMAH3j7%lI^PNp+l;BE@U"
    "eB7=1`W~hc#ZqKkdZ#9(0NOOyzffHP02M^MP@JdKrm2DpH3p2D}|@!+ui<(0HN89YB$7*<>r0+ku(3Ad@CsK!Mp5+kqptW1Ed=HehD;N{_hKBd"
    "!*Hv^mSoB#|s8a@sy5P?v55oGO{s_9G$WlYPnIi~|@*3=KGC)D`Y^iEBc~s=yTfGO)P11x0pekzLsvD!B!oHPBSIIFzG~r8dc=kZ%GH^t!D2te"
    "1rNz9HE(CSTa-8s|EgZ5>uJhCIhnp9Wk-N9yx94Y`QR=)q7rv&P_4feRJS5aQ{<I7ZTwOKC@ho~$*Vtp<+a1oEwLr}M0|Ug)>%b-CX-hA%x4bS"
    ")<NAIse5T;ur0FPvj_$iVKl#2j9CbIqp*G0R%4vnBrtSxPq+gnn!4|95gS+2B>2_F7W8fdPyloq3LAdCg8}$WY4dPfr4;?`8_Tf`;_u721+R4v"
    "+8%a81Zl|I_10^g#}q%QU~YJwKSlax0u;;Pv(4N#dx*8{MCe&aqy2e(xlnrtEW<`>ahx_njoL%7L5<&+B==b*;&ixWx9Xw!kuXIHcxjKTQKJrx"
    "m$$CcfLXJW3q5hnT<EpZ(P79`_6DGto+?c-qrW_c|tf0iBscHsx+|i*?!RGN-uHn|Rt2?sX!ssq<a!L3f%%Hv)Aj@OLw*O&ex9fCK_pEZ-zvF^"
    ")gG$kT4MIhou*iMO&X)ILYjo?+DCa(eO}4d}qtjNwx9eTq^OsO}Q2e9}?eNCSF@%3-"
    "k5g#m^!iMzT^tr|fh*U_5OuJBJ5_=KqtYC#PNo<TA_y3DN_Od?I$8uH>fAu5WHO+We&A%k3UDXd{mw|01{x;A@U$XOfFfmy7#H4A-"
    "@<37PMUw4;p*^Y0l_5%}{WIbNB4ZoSpc1yk3_MEgMUz^BCZVvs+E7)lVD$HS7yLU`ywmGcuV$Ox9=&;XO<z2oN_LB+x%kgY;5YxSabzTzsd{dm"
    "jL9b@Fm-"
    "3B6SmV{qurKfXAm{AKFsl5B<6g&Sj$^KU*yhc=>s>^>lDYQhdjl<Qhd+gWb}msf*ira;@jiDr)dQ|KmSraLyDfO%x;$%NKDIZ1^I^tw)Yq8jzs"
    "a)~ooUHPZlFD*DYFfm>=AlxOMR8YZg!ntTIpJISQ`300an^a5Be0oeRQ%BHh9=?+~Y|n)gbF?-"
    ">?<0JBsJ*#{q+iAGqzqDfK%#5+Lqz++%ZY;X1PUhKIs$v7UK0<ABe($U0>42HDJ}3m0<G+bH*8IuOTTzGNg{(1CX;@;zEGo-"
    "&_g0RNyKi)hIPve;j<Hj~18>>2W$o;4h8uC<wIZ??JL&%J;*ZOh*rO>O>4OzQlqohI{lPg-"
    "c11un7?n?32vmimbqoNyF7&7>ZQyyJ8uY_ku$?a1^{`|HIL_xrPT*=J`KhW<&^O0&o_hRxPuu_bOXmLr}sp2yf{Yswu&T?TT@wnQDm3u+R%tQ9"
    "If;bN;i>>rkR*cBlvKkYor-DPizY{@|fa>Oz0jK;7h{NBO$D)qEkG$VyrI+8}SuvTYqHq_?&ptUHlH76Xv5c<=NX0)Wr33TGtP$L*lcT#Cd47s"
    "F}L#6#l<ysmrgy!_776VCQ6m99r1+*kcAq-`=7jxDz9Jd7nsY4=NIO{|7pk0V|0#x0khP5Pd31=J@^4DYr@uQt7GlO)xP+?yh5;%I-GT-yQVmn"
    "T|-#m9&7^-"
    "W<ZnDy!Lbpz5c+di?UFK=aLlo6CeA+L15rb=gX*y@TFVf3|5JP?9CZD%fSl#y+OTdbj8qWdGyTKe5+n!Hr5PMKb|M0)=bg99U%@2D^urppVlNp"
    "v<;7jbaE62>>GwZY57A!KI9j3F*rmXTQ{;)5{>`yYiIAL(U;%QATZRkai-_ceawGroSM{`ocRMAd@j$NAviMpCV>%2E~Q@b;q)&%O*Bb>1Z8yv"
    "-8267?8>BY%VZ^&k!qkyOQ&X#CnVrfK~BPh2y9k_uGv}3O$fsPDGyVj+SNAHhZ%Ohlv#ZY3nj*EDfI5HxgBBQvH&I|&20e1p{CLa^-"
    "j4srrH_3D**i`{uEcBdz7-6-"
    "=?y<mk+~Auo_G!QKL8tnrFZ;Nk_>=efiIbe}+rDU#!M`tZmODJ+Hg{R!X=l0L9Uga{+udg;P9{!_Tj)vGy2F|N*RR~@=ixp+7p9p4M{=7xeYU3"
    "mAGR?kjd0w<{%E;rWU$|noVEj7O=p??X-L;_cV?16Uv#C{6UPY7JDeR34ex8AF~Bgk*_w_#$J5+QJkQdW)ik6d+szL5@NS!N*pIoBKD-"
    "eb>Kl<^LF((^w1gy9Szf~uk9f+aHT^GYf%8pgqZKYOk&PaAm02Xwk{c*>Eam3Xh)s4RLK_wt_*<C_qS9+PWsn=V6d1@Mn-NPr_SlCQs?4`D)pl"
    "pMyWQai8xnZK`;6y=C){a;B?f4t#2wD{P?$N$B!#bXCui-T5sPcE{b4>2D|s8sEQ)3_(Y8$UA|AH^agmWE(5YQ{i)xm8&>gO+-"
    "sx{V#{^QjgbI@waKZfMiIGb0jjZ+;fAh^~EE7Fqe}~bVk^GzbBygzTL(MBG^fh;Si%E>KElp^}Y)VYzs|&sj9pitJ#Ov%dl|%kX=vl*ugVb1Eo"
    "=<-wYYFxEAaH6Zv_DO_iFDqf*j<+RcT4@oa!-eujFbM?CiEkVY-4H0;Rfq7PjW4Vb|%oE#zclPE>fTGXw4F8Gm;(7^MId4*Sjvd!Bx>Oz0c3Q-"
    "7jpw4=&(GmwC?F(c0lPF0omNzVD(TRrX;ySMjx}G-6Ai^9{23!l<9wo{znQ%Y49AEcPL9<0Gq`?Q{n+-"
    ")WxkN>aF$GViA`mk`ejEc14fc!?Y7!VbIAi8^F3&xAll%BW2oR{?KwFud0fJ>ow-Zw&b(zsWdhOKQ>Pz+=f>Nn|+HVXgbGr>w9w34D6s&E(6%{"
    "x-"
    "|w)+UBtY_=VcLLz@Xurn!09p><Z@P|i2cd0+S%%l;)*=TZP!O_PV$W<J6AnmxE&E|*hQoftb;kytubfzA~@mX1I$l<@C_MYd(k>8AWhb#QuZ#^"
    "D3wZ3ST?Hv?4Cij}jAg^MYmy#CAr4M<&PK0iBOsQ<vfl)kdTkdq90VDXrExv0Lp0d&)qq4+9F0m@~)<>AeAy@c?FyC2z;#=P7U(6*)R_ydsV_4"
    "u<*5V0=vetdR;t$Soi_4woAo}~NPgvw%?Ma^ZvEReoz%UXc6ZnIB_?=fc#UiF~3H2gRv4>849cJ4m@EcW5qXGRQzxgi@`5=o-Wk&L-"
    "tovPMUbM_z(IBmp!NbPzU%SvdlF3^f@lIM$&0&|4XChOQ{?wvX&3V4u##~5KmfDi_G$hDZy-AV(X72HeT3!|z$jy;TpQbgpMv}>jE%nbazc|{R"
    "J`=6-Q1w}RaKhUnDRhqPbqOt)z#iZB52ZDQk+yV-"
    "9Jeo9{Zn+7%Pn$Y^rT0q^c8>iXBQaDTRzTwZ@0=DJm4%=+nDcs*K<D0RI@GjQFgfBJw9rQe=+DobBz#aNgY^gp)YdS=U8GJesY}0on~8}w_l)w"
    "`>Jb9h*bJAm6k=n^;Gm1_eAr2E6nBX@~^&UduKbxDxdJM4_o9^7pt>f>wItYXWJ2Im_NAI&wbSMKHwGfHNxliVV<`#!GE&WVVrg%e=~6V$1u+v"
    "Zs)JOM{C;Epvs0^%4_a%m8bp25?`<t6<$bNdJ}k^Ybf+ehwzO#eCla`uxSl`y^$rh<`+luqWAKQZHdr<vS@!gnMhf*%G#FuiY=K?gYs%cvRFke"
    "u8cOLh3%+ATb_t?<H1OG+LFuZXfD^(tntLiNZtw(Sa#+(&FC3Pqh}<-"
    "gB&m^(ub4m@>MF_z&`7F0d?p|5+|C)93RSlZ>BW#ZVTMxU7j~;;6}D5frg~BvD=GP$s7yng$tbFREsS$l_aw1$RKVHk_R;AY8o?=SXzc0Fi7JT"
    "`hi>g-XL!@KIP}KEoQONW3CFbUJFBhlS>ly2wb-`(rHBty0O<5yg{8^8Ob}H;z?&(?ms-|`p`+tV!aKR7OHSfSZ-"
    "U^doP8yXPeiO$yic?bH)(T8A>~vFn~m^B%S75NHgxGG1pS<AQEZ9QLEe#Cb5sW#Cn{t#H}9o*HFJX8m8QIk4rpZY7Kv=GD3-"
    "yj4&x=H_P2Dv<@+Pktr0LM(_mp`Y&OFKU#<5p0UVk5Bi4pvnEXHHDiSp{_HN-de+%yFvI$MRdc>)Scf<4!uNKo!3r6yuofSg#WuU}uKidSrp~("
    "2iXi#doW?W*vO_j;&URsPW{P+4v6r&J!A!M1Cu~Yx2C>#AEDNtYid81^hrQWo;DKkc%1hW2<~srgA6%!>KsP$&cGKBlGBeC(yJMJRIz`r{!rJ6"
    "nFVu?`gn8&j>~Sz_ZN(&8gc-_B#<SY)RNIbC=CawSC*9_5PY8t$3X{+??ao@863fMucmW&CVy>MzZE3g;f%>-8{v?t}d(PXMHUu7JfH{_#$!-"
    "U;+u>~Ta<+RN|KzEn9%YC8*+YJ0gikEC*m4(G;ToT2s;8afV1iWr`kK1`v_ZA)<5Ax>$YL(@s57j`T9=yVN1pZzTeH(cVHW;E^6f)QnzP2QJ>b"
    "s<jO}BOxXQ1DUtQ}#XLuXGdrO$lo9xRjcY&|?KX<s@O`)PYf<N45Jd;eLj<wlte`2^KWHWorrQCZNOD9?~l(HJ8-"
    "J7dv&A&sHE^waD*qTi?pcNh1WE+b73+-sYN&i6;?jnQh7+6#34|pqZ17jIRwO7)Q+lX)jhpfjYe_#-Ian@VO<$8v56BjX<eB08HR#f>74-"
    "n+y?g`TwS8{!r_vp_|+j0euP-Pm$&g4eNQ{q4P&AY?&{uV#=9`B^Uhbi%L(wN9N(zuo$)Tal_jrz0SyD~)XZ}_=S_?SaU;ZCO6npo~;p_j74{>"
    "*iY8_i_7TU_LuuJkt>u+lSrZAa!>?GpPimv4(tpJ_mU>M#K4Q`5QXvCC7T_grRM&Ut;vIp>+dc8~j>0nU8s|F365&f1SmI+4z09C0wK%;b!1!<"
    "6Ds<Jje2X-"
    ")*~$gyzVq91>Rd``F7oOw22hpl<jbl&kg5*ZQxzsX#}KRxLhcR9r!7Mt%HtNqO+R(R4)rjWn~A!3|tEW7Q^JZsU2j;wGH+nh)S^?(ixq&a83fM"
    "(>75Tpnh$$08ho4Q<2Wq_q3F?8aT{n%nIa54RAP;Udy7)x9JFga8ZmW1v{kayf~1D08jRQj;mOG%&sS&X4E?MWk*j$A}0l{Vx%lQ`{=kpFD98T"
    "CnG45ePqVVl#0(bVN3+R!@e0Gad(=NF1Bb*tH&vN4-1Fwc_ESy>x;>4U=xRA~zJX-PbtNv9<l^yQpQh~omvO$rt1AT`jOc40Cgnf@FNS0RfG8c"
    "}H-"
    "0>>zUHesr03<J1<Y~pCjO8at!7jViL<~YM2%p%`kC^3$Y9b1EX|H&S|VTs)dCURE#7qVEwYTqS}cWSWh)4b_84tf<;=5oMno;IDOf!pO;7x<`u"
    "b&+rQo8Njk<ZeMu;6e+$%QMdRfIB_mKm5q2Jn0Ai<W`GZ>VJjX-"
    "Q{dI`=$qdIXn@cT2jM_(pcdMKeosX&UU45d6`rE#kp>DvtK&j<tB1bQHyfJyj4#o8N(GGbfZ(Oc9lDP$z(PbWLFF!$V*;HW3oA6YueI-"
    "7_K6oQK2?J)i3GHa|K(=Kem6EkM8FkjPn7eIhgHEAdTjH=W~4KOulqE+ruR17=CpavusC8I<vu>!<^XV1gChL1s)0aa{I7qpS3+}?MHj+b0LGc"
    "hR12kgZzmW3=0`;Gm;p=Mq9GcE*x?I?;Gr{K4j3ElMW=2K*?O_N4B8a9;|jWZ{!CZy9w)U#X*C#Zfy?RiQ`87#D0{98SX@?>_KC4=|KV=7)%>_"
    "v)d-rr$5DBPs4CZ<|=mBo7!}zWtcGw{Eq&lQkR}oJC;$jCz%MXsK-_GqYFcbA(4h$M!A>LgSIrLJKf0Pyv+!ln|%g)#39$Y%Y){-"
    "+cIZa;4*uKJ#@2;C^nJpmbu$lj@p!Rn~>)-"
    ";XW^Q6jN<S3Zpq6>T9{2^n|M{cCY2mv;p(YB;PoSUF$k?!$f|bE%?N)ymMev%wC&w)C*`z28T@GgsnnPV~Z6YbFVu*WU;~g*-"
    "^W)%EC|^EODci22Z}!lkT$?$85)T6F6iFTZL+i4Q3ePX%IezD(g{~)L=R%)PUL$sFZt*T5P*8YnMnSN9;}l9cjuy8jwQ^`f%PV&)JtMI}@<deA"
    "`e^Q&m3LcR}pRaO$C9I1N!{kQr*iP8*PCZO+@ALhF&hL5~@vBmxa5nbS5TLJMjWWa;YAnEKSEHp4@$Klp8+_Z+na=WQIW{wmwBJxCDQndkRj6_"
    "*#{)%F~<6<cjdz*AGG8%|^-"
    "kPuGy)uu6ZAyibF5F2WBfr8qCV<wYIeNw|38woQ{TAL;$6B}Nm0hKnQHccT^^6F5B?9jzL>v@Y!VYfx@^^7~Lc1!5M#<JN{p7oqt!&NxuA>$~t"
    "E~m_)Ag^Bh|2?}z5(xCr6pk9CY0p?~ZSuoj-GGB8(tu`^Tc6-"
    ">UCE>iZAcEEZaSIaOiFpUu3b52mr%(|AvM%`gXeYLj1c!F5umg*s>6hMkUhzzB;5C@%*g8>A0XdA>Dyy6+rpk*i-"
    "R^IF1**K;qy6f3QedLbhErOwe%OueZv+&OHP<X9a>OkJnQz{6u;JV78?`do>jIdm1pz%CqRky0WI`oI7L$8S@&3rbDnW+_>@jq74G!*<P>}qSM"
    "3p(S!OGOIlwh;aaqXAI*~vlMu%QgrDJ)L_LSO{9J0t|wxftTjFrZ*&+E|pNTwf~9Y>jc$s$5io}?C!6T^4ro6SZqr`)luH;td|MGS2z@|RE>+G"
    "94mJQC{nL3i3{p@m+^bn7zZ$jI2?A+lW%X1?1H^#az1dGk|#W1wKvqR8W}u`|Eh5~v-bg>OyahoY-"
    "u9_N@T)Z+>gxsO8EIMqbv*p_ACMCmy<c{oI%$BKu>WOF8T_wVI<)50@;U+m<xAk~)6RQEZ}%{JhO7lwJF+I+SD`)F^*P#jKjZgi=gXh3sLIgxD"
    "YQlBBTVJH>0rw<JYl6XmE9vYa?lXKQ1Sd+uf5SCeOr5&h4-7uY*!n6bZ5-"
    "#MNy*Oezh0Zo=z9(I78p~}>pqh0cfyPwZfxLZnldh)1%g~$HYddy(BPrxk<drOT2%Bw1B%G|O@StO;@{+LH7CGP2&^MlAA`g4c5%gh)%~)UpLC"
    "rj3KbBkNBs0jjAx~MCJR8u4ASn~iEZ2l?<Y|w%&NFT^(D1Wp6uPdB=t+IX209oiwBlbWH=kQ*z+38a(4pbE-"
    ")ai48!+|$95bDrUe3ee3`8(r5JMk^aSh|i4fD!5^rJ18gn8uMP9TP^9JL{b?M8*Y*e^U2x|~(cFpYfAgp;}D7W%vI`-"
    "Um}kuc#b<VJ2Ij#%!9TtX}#kwZ}ZhSHW6Vg9x;^(gm#Zm+eitZV4Z6oigNXUZMIaeEVF$9e*Pj$}~c0KTkweoJgbo})>o2c79k3!2i6ZZr;54!"
    "cp{cq$!AW0Gk}dN}izNDJD~is4M;5?*5r?a^+WG@Dd<bJlJ=YBOee!naJSVX14a$3ZJR=fTkH31;aAveE&h(16a2MGyPCW&YqHH#^t09uFPpwH"
    "CP6<<9gCKXkTBo$e+-"
    "aHm0TsMLZmv$Wph{?`U9wbX54+H;5BdCJA^a+6WFnae(7*kUKDLgzdq++X`0K}+gU?Kl>ABkQ~hg;_q!49Bw5iz)V24tp{C{D^8F3#WZ|hEuf@"
    "SmWd26wFWFMup?(PJITD9`d$<Y_={5yc>zD!B`tS&1rw9JrhEuwbFJJg^B9U++UFsUz^Tsa~$i<4Y^`BM$v>`WYdx!VTQI5eM7Z0-"
    "{Bl`5WhK`xyG|7^r(W~o5)V9JYb2H25LdMWfmKCrcDXv(k}`-&l&d_%W6+~%CTHe)F#xS9uZm-q;vz69<>vVIcg^RJmrBfp%bKeqZWC@cZ_-wL"
    "n?oZ4^UM)147qm6b1IB0d1+UE{%CB5}^^JIB9J*_)}zqKSw?!!WEG=20uZLb8tAj9XL9Re28SAX~-"
    "|jUE*X<`B+$U^IT|^3)MqmM+)?ufDIlnPz6tW$n73;eK>V_#1iL(Gv6`n4U-48_`~gCX06N;J8;l5o-l?J9(0-"
    "!3am?Mn0wBo7A+_ZlHUdyvmp1}l<juljF}YKC{)#s7`T?D7Fz696DhD6Cqos!)Kj6mn@bEIS4~g;d!)8Wyj^i=t#kG!Gn}UjrloEVXBLAKcgSw"
    "6u_L{CIevd!J9c`;<5s%Q@0{i#7kWDMMT<S=Y*&Z(vDPAYcrHx)?{$S8*k#nEF7u$e(JwsYEI)9MyNqX-"
    "f#Vs&Du=Mo(ad%@)72?q(x}YCjwGH#VNI&CJA2LHfX%5*Z?Z|DA)V+>5)ElVHqFT;!dU(Y9jL}E^_V+Mq0sd%_CT1aT4XE>J@3snW@>z`_=BFe"
    "+Wnp|>Rcb>h;jVt3a8neRUx`K?Xob@u+?=&eZih=4D(PCcH4%JZNs~kg?RV0fkU<33MZSucBaO~GLlzq6ymuR2E3#*i3Di%yU3FXuhEHCk!4&H"
    "na^izwJ$5Zh}L9K9)BoiU8n(_u-somv{P=rU0D-WtkwiwdcW~(HaV<atNg{r{8WRZo;8kA<5^~@ORN)mem5G-eO|_{P}NH3n4LLf-"
    "7v3`${g;B`N^XOvpt0lq1+xcVj_oa%{eavMzhUcAx6EHXbtMSmn&j!cbO~Q>o*?s8=DhPTef&L8T^?JTuGs?Q|cwe)bN@giKi14wj_-"
    "%l$*f8>e_LgDYjmyG#)jFAjKHRg`vZkA1#Xn+TLt~<iEb`31?g2rv`6i2pG}?l1L48z-"
    "@M5f4EYa;eI%4cj9SI8c>Ull!r{ec8D?#dpSiRgUk*YMlRE<BC!R=aMT?Zgj3OtLae*pL18sI8uIV+2KA>T^gf%1`M3ge3Es*OAf|#)g$$TWfv"
    "eo&76-"
    "7)c43<Tuz^z2i4q%e(6n&BW)Za+=`;e;sLeTBkrGT;k{zIs^Owi1vIE;ppx8{HZip2sY(z5ERnsGdp*PW$Zyd|i&|?@zlThtwP8Tkq3tg$jOO="
    "yj3QY*r*EL?iNpmT64Ds|%xGA#GTH&0;GFQ9WNnXo`Nqu6c+lf3g!<9-"
    "8`(}HVJD4+}FWiLPwm<`|B*2a5O{O)?Xiu3PLbd&<O~_ynof*S5R9NY2k-(97G!VC0!P^n|cLZLG1Zey-i#=f-"
    "KD0GK2Kh*sYzg}5@1AtO`QdcRRv$2h9iDQkJHi=;b#8UKXWi~b3(WU@W0-"
    "8zahx`W7<y1<4r^^onWIT%OgMiLOw}w2v%3LbS?Wqxy3U!QV*Y*TG9C@nmO*c?_L!d-"
    "B(obZ(>V5o`J6=7IDnI8Fw@f(y2(RMHqYY*xadN58lXMc=Y`?>SGL-WrH)~TY3#Ql_2aXnyUixRp4;8(kKW5T`h=%4n`Vq4@IgA!n+;wYs_0#*"
    "%?Qqf+IyhV{w3T`GdyR3y-1`JDO?rzNc1D`WWEzv;@!m3ibk}g2^WX+Q`ywwtq?anPAoHG@8r03$>CvASd)5ZRo75^`!2l0V5&WEoA-"
    "y)<df{pAvZ*WOyMk(Nl$85vB1I1b9|79iflyB8KCnvoCx18(2X-@)ttPiYd>9C;B+&2%A9bTa(|dIP2^v0^{5A&V{oMkM}>)qAc+$6@E}#O+-"
    "_vCux@!}T9_sH)KsPz#~ooBGvAr+bdC#M?El>58?N^a-"
    "*s15A!fPVq8i>m({7;yvMltO(upUSY&hjcn{d(+x4X?f{^(v`3{UKClh|f60t~puSYAwh<IFibaoWzrusCjBb)lEgfOq2tSDbSQb-0#nt`F-"
    "=OD2YC@O})Z6`e?COqg5BH^>17IjMofhi~s`#{qBQm?K!{P?D%m9M_~2L<fdbPW|W|&aTd?eLOXX@$_I6F`+MU-"
    "ZXZ)DomKHvO5#&x2nuwt4#^suk(`4*yvd|7+{9I4j|Z%_4&<m|4%gw-gmLnS6uJkT<nO@)!gi>{^$|Eb(??KlwZuHz~CEPN1m5)*3r~sG+jdM6"
    "-@q&C5iv@ijIdp;)XEgTZbWZCyu@$kE=(g;GHcs9CiYOX-*GH?HFS9KB1d8kXCdio2|x@Uwd*YEb+7ly?{@v)+I-%u-"
    "fC{doX53<B0{ovOJu>sn5ec9)+XsGmZ`f37G>ShsmWqooU6(yu$r-<tegApcR*LWysoso(rvL%wS@v_JUAhfxrE~md-"
    "mo>+*WzpA3?ay_iV|VI+hV_LjXj2ozC~A|eWItfB>Ltx~X7tyXQdwfe(_RS+o!8L|<OFhhWZKo}v+1VRFYko%W&>K|TQazQTM_x--lbI!T%`*Z"
    "k&;mq(ZF^P0K@GLDb@4hKRZD`Ib#1T&hMXE!A9;MRr6@8gTSLP5$A2RthseDBopA$w0u4yV6%qD<L&TAkcv}R>cZp2}I?;bCyKHsXRckp-"
    "7jrxqIR1c6yCmy2(gSoCd+M|h>Tf(x}dnFxEQ_iVOUulD~mB22~WLedm&Q(?Fd+pO{73!qc>X>X+YW3G%nN#lzg>b<0A7LC+nRY6SO*&drpY`;"
    "UEl17xN%kp^;ec9u<}V@f<Jt)v^-"
    "QYO<fDmYylb3yG?0Oepf7#sO@h;$OrNrI;77%CO$TK}n<F~qee4lk(nTGt?!YlUM3wz)F2rX<WUy52Ij=a5Yamty=c+;lG8#e(XZ+U~&gqthk%"
    "U#J5j5hY0@<z$+NLwQ<<EF388P8e1<ay3^SGg5bfp0u>Fxf*xs<7?SFzUfEK+}Wl5bPC3Upp8G>A|1B0JTQl`7HyW*&j;c4z%I*$ncaCj-"
    ")0sWqzBIc4#M!WqUi269uiXdgc{Vz9y}s@}<L4d#zZq6uMj*Vk^tTA5;G6X%{>Q5&`^i4%SY!v*DOtNY;16`H4YGG+6U`?aza$$DA#_<&%Oj`?"
    "@{ye?|9cRJ_%{oSWCG8W2uozQ`rde$6xEA$zy17<LQpE#f))Z$#7w&5u>@fySK%Q9V7EynlTeX9@KbwXt-"
    "P;2wt5lTkC!dsTrsMbjD<6>E+vx?%PDm9Y$7F&YP>v{SzftN{ODpxh0qiV|_COe;GgS!+b>wC3ki{95QeWfG%M$zP|6MHm^FVvQ$s#Xl6`O>?~"
    "zi5{p*9oteSIhd+Og>XQU#S~A)Qjut#LqgRT>a=goKAe}WT`7U;yLa1o;cX6EK0Ra<|K*mbH|b}57U+VIjVaJAd7N!W4%m=>p)WyFsH*2^=G4o"
    "`EA>hc-"
    "k<BAq3Nd*7Wdh)6%9}HIUmX_A29ZJwh)Uxq~&xXU!wIrI9RC2>;MHzVejMNgY%I$r+WQb|y}&dG=~ktj^rgRXsx|qUpg3wc#`U7Ac*tv{7eW$$"
    "E~hn!qCU;Y*ERts3~0;v;qBrS!s}8yZ0>Be63+jK}<aJ*nrpq6Hk%-"
    "Pq~yrdI1G)n>Em)0E$GQTOwm=K49gT~VyjIBscN&HZl^!l87aKILlZT23&t80~q#@zkO{U70|&y7MxF7=m>o#&U^w3P%sGp|`0OrpkP;Dt)U@^"
    "lz1Gu^u6o`YiFe&S`z)$)MI;(J)d7B3BJLpRqm6)B~HbSsHpGooPp&>#0|@Ls{hNA&T^ZzScMTL>IJHqj*pEvq1N<S$DBqZ5X05jny~Wpf~iRz"
    "STGSgZ@wX>Ps>M`H#9&n|B9g-fG}p;?u5}Zq_yJG(L}7lTH)bP^OmD?YJQJm_o?$x~D)vto8(&c^Hp*0;g1mbk^tQ<tkSTO4W@+KBvpkEv<1P-"
    "9h(RSGu<(f$OqYe^XUTpvb93<_B#}eIk8g*^n;WQY_mQ!9FE1p1wRz7k{s_IH_N8$JuTl(ux*zqpyE{O*_<ynZ#l>;70}UhK^~cKGS7=r(AvRr"
    "$!eN7{MVu!f;|)r%ANs-8S<R_R3DNf2bk3uKG;psz%YAah%i?eo(pc^_?PkLS^1-t<na~(oub+-"
    "TIs7du#KvHmWg470U_zpc7iHU3y)|^=M7U{eTMex>r-"
    "FEUf9I=BO9{R17cbn%b)#e^IrzsV4_@ADb1yLiJ&uqFJms^3{rTo@K4Z@|4o~Mx8mU!Ms4nW*>#^*2kQcRH{v~)7ok!qsL@1k?o4(|5U9{6wM6"
    "{VxN<8T5(+KG?d-itUOPP_r_-VTh)~RD28u!%}?C`UezVlVx@a_p458x3jar&^pSoP98mTz83Xfv7kWl*fkOC3Ir>B}Nk8kh4r-"
    "+uaYCPY{k6_J$xn1Y2lOYu_l~;;HjQG<=ZgC9nHG_&&7P@&d0f_19@kd=phy;I9$7Twv@&>I6Y0+Y^0B^jB0s4k<r>8Xwc!aKVJ<f{i%00gOn%"
    "J_q#;bC2g}rf;~KzmO~%+9A5g3(i00Q!U^cI-"
    "Ld(1-v`S;OqDkg2n$AYO&JWt;>7`HgYw|Rez4|>nw215K!5)pGLi0GUy9pqI7L=(kVeZ<hV@y0xS5D!W`Vh-RKV^)HaTmExq>A#i_*}n1&S?lO"
    "$zrn#bXaq^sz~ZIO9(ryPTW>UE~_0@p)64lmP$IQoie@Ws;+o;?5HyhzH72Hd;r5S_refAVQn&aR^cp5-"
    "4&5Zea2C!hcF7;HK*&0;*!R3NKbKI&$<%zX~TZCSIH<fLs+4a4Am7)RkfbcHKj9`x9H@5Zl7YQ)@1&r)*MkUvelU{*`pbrqbO6NPZQ0P*peV7("
    "v5Bmcl9BeQ9gaRp$w9#R4;$W`p|%*>dyn*Q8LZAEvrCVy2rj)EwOHIHg$N0NIDWv4<Z=O0j2Q0J|kC&ywvcO=v2xyl*XiSS!uMT7k0Zw8-"
    "IybG^I<;>nvBHdrNNU-^y^>R2|w7PH);ct?yyL=HH3zsP{$0z1+)9^<|~vd@_GhV`)iOauh=nL&;=5GdZRa&e&<o7-"
    "Hy7BN7<PL=uRl8CjflMLm-BNvmTl#qf?|sn8BRMkp^@#+w)#uterM>xH@5%;U2|5ll&aJ@%T;Yr6SWbyUC8bsf`2y{9PFdctg<=U&d}yy|nl-s"
    "Pwpn!qXr^G40nZs*tA>c|?^=8&#vy#g^`>6f~!D;h#HvsfYPwFj|5wW!NPrgE<4b8XCj)r-"
    "^W&T^eoxmKyr$r1D8UX9+VvF>3h)H4hu8Owdz6mTGA?kswi;iMBv3ikcaR&R{OQj5l{(gR%d{OX@6(LdaiP@h;r>i=AOfEw|R>hYGM$kB`JQyk"
    "y>ZNE>iDvb{{ihsEaXez7pn$N^HDvdlHRTQz&i=rwtk_KeDW5xcfMK{v8q{m67GnX}<0Oryh`(8XvED40fH;Fl-"
    "9zIh#BsircF8aHl!YVbOHti`<Q(h;QIuyzJ`b#>e&J^g3PO24WEfb+2*4F&XW5d+&HTLQw)+vaYO5><AT`c<@YZ-YhS063afAx%p@PnrDla}aB"
    "ec&0I$=ab$wNT;g(0BTiZp*x*-{>h;>d(eai=2|URFzI(sZ_R(D4frATc)??sYJ)T_Xy-"
    "I)#pQnu|m}{r@=l|$<Bd7Ww{?9z_q4yZp%_e@R%zJ-5F0~D%6_0h+_^Jgm5K#X8iJ+DrbXE>Qmj;QlC-pR$pSH%HtZ+fFWE^V@&(Lq!{ifz>{~"
    "ynu&QC^7W2N^t`rfr|M9*rg#2}8WB$d(@66(&J^?+YTy;r5@*cr)C#TALC<ECdfnL2nMB5{XzW}&J6p|v(33k#@~+U_UC|s@LrgKqS1h4e3f)|"
    "2!K_j$8&u(1gXJQPma@vbtE)c$*r))%e{*y}x7-n$L?W3a(-6x96{!vPa<?b3?DWdkuSj8ESet}Tl<t$S{R(HRE-"
    "G71J*imfJ!bowr_>bkRMskjt3InpBm~PXS>hzk^+2l{&#8;kZIemjygD+F6h5LY3uwX&N}L8V4Jm@cu<mt+s#>qgJi)D5Ok-v_x3tu!tzn$=JF"
    "z~6)-#5!jNhV*+OKumqV-y?%i649OsmM#Rehrb{v)gEBe|p|uI#ku(~zIzZ+bF7O7Qu@kGkx{(`r{UtaE<KYF0JjpDK~nbv9Su<L-"
    "%gKgsUM{J<e}bZ<x!lez8llXmW8Fz<#rH2TquD4Nlh;ha=ATDS^3%AeE_+HzSpRpzOpjy`)Y*90QnQPF}R+F`_iTe6v8ed=LJi`hOIHYQbQ#J0"
    "FAYD)wyxue!>S1+HrnObtnU8rwGd>0qQIqh}7U~SImkJ_ei{;TG^?t1e%J*HZG@6#qrni<_8j{3xL&WMxVd8fFa%N(@jYRoQW5XP9WH|t!`1fC"
    "(4FS(`ZgcHq0pC(OXuOjFkcDhb5BWO<_rqYD5tkPKL{ETE0@wDQ)XHxIRa)>Y0ey46EJuzp~CK+w32Mb7M0nt20sn0kgD5!NK;h@S@q)5)y^nR"
    ";#NqMf*UQ`^Xd=Apl755wkvoYwc_;>xYxS+31ZDe-f_=GHq^cGjNM{9p^QI+VRYGd!yfAy29bwKvMH{p<~oQZu*$8|~#S)ndmcOKto`bj;Ng!Q"
    "rI+NwXPOy;=G*98q#8?009L@$itV%&xQ)_l4TE1e1r<7MjdB}F=^r+I)JooBQsOMgWo<_u^{wX!&(!R%K@!kEkf)#Zj#2y{i|lIju307|?sg$C"
    "{<xR)zxLIQP|;2fk28i-"
    "9>(y3B6MtI$3oLH+(izOY`OcLnk%FR(_xr4JsL_*xpJ|$hF#_Z5iMe%nPO3Kz}s?ZuWWx393m4djX{+@J?Bbsv0iZ!M=sq9lLZm2m8s7C~Y!go"
    "cL>6D(-O$89gYf2!2R&=F6qX}U+H(f{RLZl@X!+#aqj<YJ%X4giyxGEgZA64Wj`8_JtPr~WZmvupP+3Ji(Qxv=TX>?kF>~N<=Blc*M%-"
    "?KWLCIzac^d0<m7~t1?C!L-"
    "EZR|vG}4GBkcQs38&j%_YhH0auT3R2x;n}zmgY;{;#F0B)@i$Dsa(s{nRgY;dDlP7^|3nhj`uwe@?RMRd$iLIo?se($L5$L`H?a`Pe108%;yC1"
    "Eo<}^$26B1CUHZ*p)<1y#=c3lDGh%l*6QEMm}Xh5MXFSe3TwLTT{@{OcTvT2BJ{<W5`{RqX{VaFLLcTl>{LoTQ_z@Jv?s)QA*P?6RedTHO1{s8"
    "qRDZlUOM-Nmc*Gm&RlQD+^<lVwUU-"
    "9)|18;by4{;H9lAE*{`}3*4!U?%HV>Ub6EFqOyw%kr)ti2HDiey@r{PL`gTAqsa6v<DuzPk=(Iajnh@lA{T(HEhNDC+sFq|@iEzTnWGoE{Coy<"
    "j{7vQRP|Y*5%I8!^{O&JtuWNz!IyI;cL39heCn20}G;|iiZEh!wb!Eh6*opKdM_nndx#>p)#3Xj|)B7D3(bBo-"
    "nar!YFSePhT+uXOugnW>G~6Ck$!^C3vfgxsN_5TBA33_I7Hrj7ZBP@}kIyL26$YDQ73pV1^Rv4gM{`5HvGb-_>4edb7C!eicD+^dExDv-"
    "RH+HI7(%XE^9Dnm3bYV-loH)d2%l1=L|O&BA6tv<?&STQF6f3%Xp4-UwM-f8&~_cvMg6Fix}-"
    "JwUcZ<0F9ov6mH0gERT!pCol$pB5X2I3XHlIA1T&j0+9gYA7~}d2jnOtetr*5Ji=Q=<KQe}qv?Y<<p2q1-03*1hC^q-"
    "qdSg7B)rkW#U)oMr&Mc+gnGG83Jy|QHZrBvEz@M=YCiE%3oy>9l;2Q?+!W5K5?kJQNefm~e2e?X;xTsz<aW;eHul6a7oZii=j=Fc>T#7M-"
    "(1QMyde%ACCouQ*E~u*S+XybnW(2#`jAKe8hH%<atnnOBDAVuif2Rc}bV;{$NOj4T<)`E5h52+E47#WEn06^!>-4>js6-"
    "7pEOYda=Y+cQuI#RE#!%-Lj-pEa$khPP%<fYrD>RuL4Z%L|F8t)ow`9K1Fl@d!kT&kVT&b~~l+BpCJ9+N9iuI)mwM{E!d1t%7b97CXJ{Z!!>Wa"
    "<J?xGW|y%T9j3|$#aR!x7Cqk80O2$uA=YVfd=w>D^%Cz_kHPv5IrOFdt;!8ttNd4}?gmUvDvjdvAFiJH@e;mqej`nfJ-"
    "KECg|$CUP>QlTtTfsU(O%XM5ytkn;?s1WST-mFQKsXyEGE6;BC=Z2;^8QW-"
    "~37lj|`$x;((;j`L|G5wIl&i0OH^L2lsd!eaTx)$_g%Lt(vBy2>g?{s_7rdvw>{f!)VA~T#ocs8i5y>FR)r;MF$kPkKbmxet|5H43dR=4Kp)sD"
    "$Ztau5`{}@GrEpYIN3v!7&Bhd~5fOBEo?a9ks8CNb8A2#4)rvuk!w5@uk~gP~`;p5uhIH<7cW+(q`MPpPk2-"
    "bRSaF@{Nk?kYf<U@3n2EGxsalapzOracds=frk&L7(<^yg)2jU3yEXj45C$u#&{#u7|K;77;-bj79p^NHDJI2z+-RJh_y3>nh{sdWfUagL-QW}"
    "=o>yPzyxtic<3!4X+XE23yZn#d<mc2TwU7qVcF6-t^)ydXzWh<038p}?N;-"
    "sfkjn|*zY5jA4mQSNV{oG^Gg+y8tMOPXzmTR7=NTFQaiDIPFdaf#s`gA4%OO&Vhy_(Ekg|b-<xc-YqmF)zuDo-"
    "+fr@lVBJ?ynng?~$zy3eiwWlG{}Rp@7>vCi{xL)fPQ<fu$m3vN<|e@E-mf<tQHIl=cd1mjO0(-@X1ndM$N+|p*X<7-uVYS6s2U-"
    "<7|(rT~zR%x&Dw89g?r@U9pb_Z&i?*Tcf?M_UsayQrkCps9zt_@ohM+}|VrOWzKtF=@~{LhIR%EwB<bnz=1$$51kTbcYzk*>cQZ)304>I+>_C%"
    "O{rRLb_;)Nq#RYi&}2j%m48D3c&Mvq{68?Ho@%ey6+mK|%aW?HH*WdP({Evrgy}8TGa-wKVXmK5(`8D^G}wsi_j)q79!i2xCdFQ9C}cuCHZssO"
    "4R%HHr4L;W3iw;Z?>l_r08V9@jo~W^uc}#XPIiTBZGZx28@sSBkkt#xQ{0zD*@xZ)&YJ>qq_5DK7`qnRPNf)cUG1oYs>J;U13qcQzK|zgwnsm;"
    "R}2?a>dK!%k&5k9&y*V&~W@ZT9)VF7?EmhRal>@3d1lv`X)2ndWPW7U?%yqG$EB-c-4^=%5Omf|c!?K;G9?-"
    ">0)v)(H=z9_hT`8In?S%VjOBy;alPyRlmnDAx#jFr9IXq>cMJw%Fc}TCL*CwbyB}MrK*2eAQyFuIseY*rTars{`NY36^WLSM3*cMm9Um*Dy|L5"
    "<e@P%et(5CwYIRSPpBWhI&V|TZdJt-TGRGy^>CKno(Wqa8x}gR7Y|Z$tksFqvD-cYkm0&wPlI=vCi2z4`M2#ZFo4KYuc^@%GFIpu(eiEwCVh&1"
    "laf3ICbAEoot0OR~?C_6E-)U>6O^SL6tEbNTnBRYHFX~%1EY1WMrv^RQaUXm`Jx3%fz7P>*T5%cQlhYl1QczlL?_2$&4i#n?#>-"
    "g4r2$;i`&tOxD4z)@mnmhL96{v5sXXwrZK)_jzth-tq6n?&|zR)ALPLTkj`f01FjQv69?1eZn?5Xuqr%%~nU6xym&T^U=>EjKAt#&GgRF9GuJa"
    "xjxs!?!+k96c)=U!M*vjk~yk*z71ldCo*k<{<(hE3kqP86S*xnvtLUT!4Ep-"
    "(~oy}gelZ@_l*%H?QcCoDmz`J>Ca!OP$Cm6D;k{Fk9vxATA=TBvU;7q(iP3ONoRFqrqh~qwdXq$s8S=^dMdvk9}vTbtkVZ{Wr1<l>B8r}WvMcL"
    "Vr*x2`y@2W|IS$_l3ejR^|<nNUdGQ3<?XnXSUUxWV=jzJMH9(h&jUsiLeJP9u`yUDFwmXyKPi$trP`z;t0LGGfl1D5$k$mdRgP?CbULdjsDUf?"
    "z3EB_r80i)G%ECo@^wOm+T>o$%^Ku%pd_ZY9~KnO28DRtzC?MN$$nW!xys+y#p=Ns4WkiR-aQp6SNjx<b?7BZA%ls|_v=b?nsQJhNg|du48hd6"
    "QH*21YI{D=s_@}$mjwM*pQt^9F(!I12GfZLiRW8w&`#~vI;F8It5K-Aw3@J5MfyhDWDJw#s>^b9c1K?%^Z7{?+NCs#RiOh~;T)7s6e(Yu)RWI-"
    "WN4eqW@22VQ>sUq^0impx$0i;2gu}v!ubb{xtF_;dyX4<e`6Kvzq5W5T<UYoLihJq`(2VF+Z1$1S%hNW$&mINgOhn%-"
    ">V^kzN2fiI|iyWgj1?Tsd~|qTav6}9mO<fb{$h9MH!C=*5ihHvQ;fvrx4bwTnBvyWljlmFlD&6u0U&4sZTVV#TvtPb!58+P$uI!bRmLa?urcJA"
    "Fa0qWVq^WxB0!bw#U`OGB-EEKdm=HH#JuIx?dNyU0wKC=2V-"
    "`KHW<@dN74PoMjFJJUiQxxoSr^{|c#!kESlIsg`wsmL*E`POcvH2qu<zPtn#TASNud2Y*sBOFZ?xh);}+qOQJWs6g#GrBklhhEd@2$Q~S2W6r5"
    "5U#SIa72rI|ZJwqyf9-$tCz*ynr|amLCHhc-&V*R5II{J#e$el<U*lA%r}T!_E5nl@<8?ucwNI~0dWcn8uSweIew+*%FojJ@Ay-CpYec7-"
    "SNss27{)+$(1_Vw(k#C7+~PaT@N`CRUZ6xzVoc~qiKi>is!Gcg%lvMw<4i}Z%UhbGv-(mW=|K%*m)>y(+%-"
    "K&dqy#v5K>r7BS!NqA7~T>8q7t@RCSDx>P9cRxr4JM!?>s@jCZ(2rrO#3vq;;tK`HK{XvvR>FNdtwStp^|Q}K}wYnt}!3$4*1-"
    "PS3EV4UMk&R;ivi)GJ@cXiWgV%ZAh<S#W+k$MnBS4x$_CD{p-iEY3u_l;wA*0uJ$x;+aGoeE#%(~7wS67L!F3Z?%-Gt456Aw0rVqsj$X540-"
    "w!4T8-Pbrm~%5ZY*E=};v$XX4=X6_sG0M|9x30T|p1P7GCE_Zu%C&X#uoj9#}9My2PXdHVqkZhT2w=2OkCDMEK>PxQ_T5{#D)a89H=tXjz!W-"
    "$6$31#Tg}PtoG*HFL(j_G*g!yXX4%@>dF^MMbSZYgideM}AWD-SE(dQ=%xuYY_HZxwjrRH;W%5R^8%2G6qRjF5$1_ZNHDKsGMbmp0XL^78urO@"
    "$z<adq5NZa=j>nYWG&W}6jIYeVBL~_tsO=p#-"
    "#k!`qbXoHih*3f8|KE0&qa_<Nd7KQQ2t9J~v=K30;+o#(mLBJt9>Zp~JG4S!yrwF>s$k}+Qh!$hyVa7~G~CzYwB>`%vGOvddY*W8=(s*rk)Bl;"
    "AIUQ4L$gPp9!ec%U=;kLG7j%cs?BrGjf&bhvalEFtff@8ooJNrx;v=8D${)9BC07>3Spy?$P8S*=6pd2(qwwD(&zp`JnBplDH7>za<za=>KU~t"
    "Af5*(Ru<RwJ|~nMP^3Z%_4|PHY8;TnR{@uFl|qFDG@@=mlJA=PO?5EqtLyP^wV<rJj(dojdrmc-OUmRPB{`MkA*E7ArOws#8@5Mp1&#QO=FZbR"
    "u1sE1GLI>R4hmtUqUo)0epGW_QYtGv^YAq7sn8S(wS;g!CW`Uo=wrfpmAcF)iKj{9J<nV=r$FhX(3F>nrzZva8;Lwa1KuQ%g@ilBb`EuzM_tBH"
    ">63=P*4!koaYc&=<Q1Y>NQJCEv8{n`Q?0*JtwjX;_NaNpuz-tt&b70q^!0?}arNVbW|6{k<Y^(-HP?7szIP>__o&iBu4yqP>Qr-"
    "@nU=ZNH#LOvlhS=&Xx!Y9l<5^J^?O2imQu~+l>0dr`tL=vh(ul_f|;DxtAsI$k&NS@o^c;kIOa-w#p}=OvMn^DY3|(A864GO!g+`bHK*?hy-"
    "GN<sKZPeGLLB9AcB{OW;%6!%cl9i%9Tl>GRRj8|Fy_-oEg-n1zG-cjcJhKTva18SWje~ZeN;XyJyDIhzy@`C((z7Oe2Ioo@!5Iyx*EeS59S&e|"
    "L(U$@-"
    "yh@Vnrd{clyFwJO$XnQmjV#G?w~n6fbXY_UGoEze+V^QtPx*%Zw<ETfx_=e$O8vgRo~s=DO)TqDbAIC+ZlIc%P1vQjysYuc@y%9VKn&98G%$DJ"
    "tri1PHJO7(kP&^%q#avhfKwi~M;eyv-YEU>@-H@~6Is1L{WmI`&Z!g*RnzFE_pQNQ7Y_lPf%r$dx#C1>>}g<8c)-"
    "L!NqXS9^l`hfyXcY;Hn=FybTXvDXsB+!r*Byo#Cu5(ShIIn)R;&oEELm=C0KC`vdVV~)uzKhYEbM{U&#dtcsRizFpRj-"
    ";l+_d0mhI^j!P3rL#^_fQsFOb3%TCj*X781=s!uXJ2-XV(LlE^&j^EmZ*-"
    "BU14n2PbYGkD*fcA4}im02YEpP5NxMq|%I7Do1ej!I82J?HyhY@(OJ94gd+JUvgP?0dR^2%e%+#`k-iG-"
    "eXdQ$+KmZ)~f_6HXMb<MW&m6zO528ODC6us%fsZOC9I$^3yzWss-wR<{tzvwr4DPdMeR(x07voYG@8cj#{jc9!rH1Tupt9(CGgvUBaM#~bNYbr"
    "+14HH%VDeN3WQvj}5|e_M+*6MOxwm_j_WNMkzDJWB#&d^=n{MpKumT-Ox8+3aUm>u%4_H)8_kdrNc|_WgwMD=PH>6&mX<9%FHyP%qBtd9KTn_I"
    "Gnu)2P%~5|~6LQ@N<=T$lZP%Q(&e#`A%yRHW<9wK%8ml&5Hp$X;WaCo}W3U%CF>n9B`4LmXYn;D3zLRQHcI@Etnsu-"
    "z(8JLfo(nZ){y*ofu~q&d@R$OPBTn$V3nh7rqyenyA;h8NomFw7aS1B`X1EN72j)--"
    "Nvn*Y3;n(FM7a3)|L+Y6dPG;^G;V@{Q88sMAZ(ilV%^BI9L#71()y<IP{MboL)ec+$-Y@)fFBnHxmC*8+x6p72~$Vm;RP>*}M>YSdZNb{-"
    "i&u}!U4DbX)nA5yxQK6~M)`7`X=stfv@ysEHnZG<M_Y%&%HQ$XS_x)#D&8|2Os)=t`JD~|&(bI(R3V}@VUty}>DOGxsTN=ViS8DrlTC*wElN9M"
    "?O0>|=`m1`{H^nyL9^a@{sL7ny3smSC&m|t!(-"
    "dnY$MqzodWJyknSPEyp68aH<eDD#=kv1nKG&TMc3cPjL_4niwt>TU1>|diIn#Ai>wH&ep$;oo=ai=k9h7OK-"
    "G4bZ+nN@^HMJl|BUGwcx~TrD(%0JIbHN<tX}6B)RZjTq#dPc!IN@7V-lI@wIcbz(H4eC_1fSNOR-"
    "J$boTX6z_I_h<)QYG;ZtCyK^_=K=weT!lsQYvpFqCTDOC#3lu)>`G6~tvHYX&;!LNdC7X?X!yooycP#!R_2HOzPm=_HYcu|b;9)OWP@B@OeU_V"
    "D?0GwyQ6YhPv(=sW*1u)O;i2GRlB2Y0tWF&Rwq++|+|FoU*?Ad>;iB9*(`>DG%JJwPb4xFAz?64_e&gD`k90A>W7lBssRDOD?)(~dt7$ger82Y"
    "tVAsc)1u56V5%W{6L5vsI5Y#!{@&+*St~(3R^^J0h<*>o3~&o~S;S5iRp=YFVz@9#yuc$#$6T)L%#@4Rfb7bbV^1znejxXMx&2iL$&{uCqx3{f"
    "s=Kt;{Bq*K|o&)lJ!&!AClw5|yYxD}9Qb?~3bN&Z#g?&=KFbWJH8w=bAL;pxUrnZ(?MPOyA)6kw!2>&DrI%#(VgSF6oMb`B8KELh+t(ogaKH@>"
    "!01tvrDe{eeTCIGDmEy}@D4X0O`Q&<V13x2Mvcp}z4riiKQ~%|4nt=c2?@yw(@hW>-{3;5N<SfM=gtut)9KEOQL?pfiEQl1enM#})-"
    "2_w5$@6~<WwQmC$;zP4?OSDdWdoSm*1rIW8A0gE-k6PAZ!D}v2`b4R(_p<>TQ=4-biI2QXta2i*X=sADWhouK-"
    "=%>{^{;#(QU;^C<B8XEFf7Vv-&%+5JBJzQNmR>bo&^YR0eBrxjOKlzteJ##7RJL8L9mm|&bY8c0SvPc2=XF&(6-"
    "q?dlvu0sgGr<(u|6p<9ks3Zj*o}E99yMOCy*E|#P(QURy-xXF)x-Y3gN1vx#B7Q0?$x|Q5)Mmal&aZ(SGU$^LFTcu@^mO-"
    "IyFD63B(nHL>PM2&4F1r{M1HldMveR_PnhcGt$Z^|oj3{{fctFb4"
)


# ---- text width ----------------------------------------------------------------------------------
def char_width(ch: str) -> int:
    if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def text_width(text: str) -> int:
    return sum(char_width(ch) for ch in text)


def clip(text: str, width: int) -> str:
    """The start of `text` that fits in `width` columns, with … when something was cut."""
    if text_width(text) <= width:
        return text
    out, used = [], 0
    for ch in text:
        w = char_width(ch)
        if used + w > width - 1:
            break
        out.append(ch)
        used += w
    return "".join(out) + "…"


def pad(text: str, width: int, right: bool = False) -> str:
    """`text` cut or filled with spaces to exactly `width` columns."""
    text = clip(text, width)
    gap = " " * max(0, width - text_width(text))
    return gap + text if right else text + gap


def wrap(text: str, width: int) -> list[str]:
    """Breaks at spaces; a word longer than the line (or text without spaces) breaks anywhere."""
    width = max(4, width)
    lines: list[str] = []
    for paragraph in text.split("\n"):
        line, used = "", 0
        for word in paragraph.split(" "):
            w = text_width(word)
            if used and used + 1 + w <= width:
                line += " " + word
                used += 1 + w
                continue
            if used:
                lines.append(line)
                line, used = "", 0
            while text_width(word) > width:
                part, part_w = "", 0
                for ch in word:
                    cw = char_width(ch)
                    if part_w + cw > width:
                        break
                    part += ch
                    part_w += cw
                lines.append(part)
                word = word[len(part):]
            line, used = word, text_width(word)
        lines.append(line)
    return lines


# ---- screen --------------------------------------------------------------------------------------
class Screen:
    """A grid of cells that is written to the terminal row by row, only where it changed."""

    def __init__(self, width: int, height: int):
        self.width, self.height = width, height
        self.cells = [[(" ", NORMAL)] * width for _ in range(height)]
        self.sent: list[str | None] = [None] * height

    def clear(self) -> None:
        for row in self.cells:
            row[:] = [(" ", NORMAL)] * self.width

    def put(self, x: int, y: int, text: str, style: int = NORMAL, max_width: int | None = None) -> int:
        """Writes text at a column; returns the column after it. Text beyond the edge is dropped."""
        if not 0 <= y < self.height:
            return x
        limit = self.width if max_width is None else min(self.width, x + max_width)
        row = self.cells[y]
        for ch in text:
            w = char_width(ch)
            if w == 0:
                continue
            if x + w > limit:
                break
            if x >= 0:
                row[x] = (ch, style)
                if w == 2:
                    row[x + 1] = ("", style)
            x += w
        return x

    def frame(self, x: int, y: int, width: int, height: int, title: str = "", foot: str = "") -> None:
        """A thin box with round corners; the title sits in its top line, a note in its bottom line."""
        if width < 4 or height < 2:
            return
        self.put(x, y, "╭" + "─" * (width - 2) + "╮", DIM)
        for row in range(y + 1, y + height - 1):
            self.put(x, row, "│", DIM)
            self.put(x + width - 1, row, "│", DIM)
        self.put(x, y + height - 1, "╰" + "─" * (width - 2) + "╯", DIM)
        if title:
            self.put(x + 2, y, f" {clip(title, width - 6)} ", NORMAL)
        if foot:
            self.put(x + 2, y + height - 1, f" {clip(foot, width - 6)} ", DIM)

    def row_text(self, y: int) -> str:
        parts: list[str] = []
        last = None
        for ch, style in self.cells[y]:
            if ch == "":
                continue
            if style != last:
                parts.append(SGR[style])
                last = style
            parts.append(ch)
        return "".join(parts) + "\x1b[0m"

    def flush(self, out) -> None:
        chunks = []
        for y in range(self.height):
            text = self.row_text(y)
            if text != self.sent[y]:
                chunks.append(f"\x1b[{y + 1};1H{text}")
                self.sent[y] = text
        if chunks:
            out.write("".join(chunks))
            out.flush()


# ---- the globe -----------------------------------------------------------------------------------
def load_coast() -> list[list[tuple[float, float, float]]]:
    """The packed lines as lists of points on the unit sphere (x east at 90°E, y north, z at 0°E 0°N)."""
    raw = zlib.decompress(base64.b85decode("".join(COAST)))
    lines = []
    offset = 0
    while offset < len(raw):
        (count,) = struct.unpack_from("<H", raw, offset)
        offset += 2
        lon = lat = 0
        points: list[tuple[float, float]] = []
        for _ in range(count):
            d_lon, d_lat = struct.unpack_from("<hh", raw, offset)
            offset += 4
            lon += d_lon
            lat += d_lat
            here = (lon / 100, lat / 100)
            if points:  # long straight stretches are cut into short steps so they bend with the globe
                before = points[-1]
                steps = int(max(abs(here[0] - before[0]), abs(here[1] - before[1])) // 2)
                for step in range(1, steps + 1):
                    share = step / (steps + 1)
                    points.append((before[0] + (here[0] - before[0]) * share, before[1] + (here[1] - before[1]) * share))
            points.append(here)
        lines.append([sphere(lon, lat) for lon, lat in points])
    return lines


def sphere(lon: float, lat: float) -> tuple[float, float, float]:
    return (math.cos(lat * RAD) * math.sin(lon * RAD), math.sin(lat * RAD), math.cos(lat * RAD) * math.cos(lon * RAD))


# Which bit of a Braille character each of its 2 x 4 dots is.
DOT_BIT = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))


class Globe:
    """The Earth drawn with lines of Braille dots: its outline, coasts and borders."""

    def __init__(self):
        self.lon, self.lat, self.zoom = 38.0, 22.0, 1.0
        self.lines = load_coast()

    def radius(self, cols: int, rows: int) -> float:
        """In dots. A character holds 2 x 4 dots and is twice as tall as wide, so dots are square."""
        return self.zoom * 0.47 * min(cols * 2, rows * 4)

    def _turn(self) -> tuple[float, float, float, float]:
        return math.sin(self.lon * RAD), math.cos(self.lon * RAD), math.sin(self.lat * RAD), math.cos(self.lat * RAD)

    def project(self, lon: float, lat: float, cols: int, rows: int) -> tuple[float, float] | None:
        """Position of a place in characters (column, row), or None when it is on the far side."""
        x, y, z = sphere(lon, lat)
        sin_lon, cos_lon, sin_lat, cos_lat = self._turn()
        x1 = x * cos_lon - z * sin_lon
        z1 = x * sin_lon + z * cos_lon
        if y * sin_lat + z1 * cos_lat < 0.05:
            return None
        radius = self.radius(cols, rows)
        return cols / 2 + x1 * radius / 2, rows / 2 - (y * cos_lat - z1 * sin_lat) * radius / 4

    def render(self, cols: int, rows: int) -> list[str]:
        """Rows of Braille characters, `cols` wide."""
        width, height = cols * 2, rows * 4
        dots = bytearray(width * height)
        radius = self.radius(cols, rows)
        cx, cy = width / 2, height / 2
        sin_lon, cos_lon, sin_lat, cos_lat = self._turn()

        def line(x0: int, y0: int, x1: int, y1: int) -> None:
            dx, dy = abs(x1 - x0), -abs(y1 - y0)
            sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
            err = dx + dy
            while True:
                if 0 <= x0 < width and 0 <= y0 < height:
                    dots[y0 * width + x0] = 1
                if x0 == x1 and y0 == y1:
                    return
                twice = 2 * err
                if twice >= dy:
                    err += dy
                    x0 += sx
                if twice <= dx:
                    err += dx
                    y0 += sy

        # The edge of the globe.
        steps = max(24, int(radius * 6.3))
        for n in range(steps):
            angle = 2 * math.pi * n / steps
            px, py = int(cx + radius * math.cos(angle)), int(cy + radius * math.sin(angle))
            if 0 <= px < width and 0 <= py < height:
                dots[py * width + px] = 1
        # Coasts and borders on the near side.
        for points in self.lines:
            before = None
            for x, y, z in points:
                x1 = x * cos_lon - z * sin_lon
                z1 = x * sin_lon + z * cos_lon
                if y * sin_lat + z1 * cos_lat <= 0:
                    before = None
                    continue
                here = (int(cx + x1 * radius), int(cy - (y * cos_lat - z1 * sin_lat) * radius))
                if before is not None and (abs(here[0] - before[0]) < width and abs(here[1] - before[1]) < height):
                    if (before[0] >= 0 or here[0] >= 0) and (before[0] < width or here[0] < width) and \
                            (before[1] >= 0 or here[1] >= 0) and (before[1] < height or here[1] < height):
                        line(before[0], before[1], here[0], here[1])
                before = here
        out = []
        for row in range(rows):
            base = row * 4 * width
            chars = []
            for col in range(cols):
                bits = 0
                for dy in range(4):
                    at = base + dy * width + col * 2
                    if dots[at]:
                        bits |= DOT_BIT[dy][0]
                    if dots[at + 1]:
                        bits |= DOT_BIT[dy][1]
                chars.append(chr(0x2800 + bits) if bits else " ")
            out.append("".join(chars))
        return out


def move_on(plane: dict, now: float, frozen: bool) -> tuple[float, float]:
    """Where an aircraft is now, moved on from its last report by its speed and heading."""
    lon, lat = plane["lon"], plane["lat"]
    speed, heading, stamp = plane.get("speed_kt"), plane.get("heading"), plane.get("position_time")
    if frozen or plane.get("on_ground") or not speed or heading is None or not stamp:
        return lon, lat
    try:
        dt = min(150.0, max(0.0, now - datetime.fromisoformat(stamp).timestamp()))
    except ValueError:
        return lon, lat
    dist = speed * dt / 3600 / 3440.065
    lat1, bearing = lat * RAD, heading * RAD
    lat2 = math.asin(math.sin(lat1) * math.cos(dist) + math.cos(lat1) * math.sin(dist) * math.cos(bearing))
    lon2 = lon * RAD + math.atan2(math.sin(bearing) * math.sin(dist) * math.cos(lat1), math.cos(dist) - math.sin(lat1) * math.sin(lat2))
    return (lon2 / RAD + 540) % 360 - 180, lat2 / RAD


# ---- reaching the server -------------------------------------------------------------------------
class Source:
    """Reads the server's files from an http(s) address or from a folder."""

    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.remote = self.base.startswith(("http://", "https://"))

    def read(self, path: str, timeout: float = 8) -> bytes:
        if not self.remote:
            return (Path(self.base) / path).read_bytes()
        request = urllib.request.Request(f"{self.base}/{path}", headers={"User-Agent": f"renbode-tui/{VERSION}"})
        with urllib.request.urlopen(request, timeout=timeout) as reply:  # noqa: S310 (the address the user gave)
            return reply.read(8_000_000)

    def json(self, path: str, default=None):
        try:
            return json.loads(self.read(path))
        except (OSError, ValueError, urllib.error.URLError):
            if default is not None:
                return default
            raise

    def load_all(self) -> dict:
        return {
            "stories": self.json("data/stories.json"),
            **(lambda doc: {"alerts": doc.get("alerts", []), "voices": doc.get("voices", [])})(self.json("data/alerts.json", {"alerts": []})),
            "briefing": self.json("data/briefing.json", {}) or None,
            "conflicts": self.json("data/conflicts.json", {"conflicts": []}).get("conflicts", []),
            "aircraft": self.json("data/aircraft.json", {}) or None,
            "listen": self.json("data/listen.json", {}),
        }

    def answers(self) -> bool:
        """True when a Renbode server is at this address."""
        try:
            return json.loads(self.read("data/meta.json", timeout=2)).get("app") == "Renbode"
        except (OSError, ValueError, AttributeError, urllib.error.URLError):
            return False


SERVER_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._@:\[\]-]*$")


def local_port() -> int:
    """The server's own port number when this computer has it free, so that the web page has the
    same address every time (a browser keeps its settings per address); else any free one."""
    for want in (SERVER_PORT, 0):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", want))
            except OSError:
                continue
            return probe.getsockname()[1]
    return 0


class Link:
    """Finds the server: a given address, this computer, or an SSH tunnel opened and closed here."""

    def __init__(self, url: str | None, servers: list[str]):
        self.fixed = Source(url) if url else None
        self.servers = [name for name in servers if SERVER_NAME.match(name)]
        self.source: Source | None = self.fixed
        self.tunnel: subprocess.Popen | None = None
        self.label = url or ""
        self.error = ""

    def ready(self) -> bool:
        if self.fixed:
            return True
        if self.source is None:
            return False
        return self.tunnel is None or self.tunnel.poll() is None

    def connect(self, ask: bool = False) -> bool:
        """Opens the way to the server. With ask, ssh may put its own question (a password, a new
        server key) to the person in this terminal; this program never sees the answer."""
        if self.fixed:
            return True
        self.close()
        here = Source(f"http://127.0.0.1:{SERVER_PORT}")
        if here.answers():  # already on the server, or a tunnel somebody opened
            self.source, self.label, self.error = here, "localhost", ""
            return True
        if not shutil.which("ssh"):
            self.error = "ssh is not installed"
            return False
        for name in self.servers:
            port = local_port()
            command = ["ssh", "-N", "-o", f"BatchMode={'no' if ask else 'yes'}", "-o", "ConnectTimeout=6",
                       "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=3",
                       "-L", f"127.0.0.1:{port}:127.0.0.1:{SERVER_PORT}", "--", name]
            try:
                tunnel = subprocess.Popen(command, stdin=None if ask else subprocess.DEVNULL, stdout=subprocess.DEVNULL,  # noqa: S603
                                          stderr=None if ask else subprocess.PIPE)
            except OSError as exc:
                self.error = str(exc)
                continue
            there = Source(f"http://127.0.0.1:{port}")
            deadline = time.monotonic() + (120 if ask else 12)
            while time.monotonic() < deadline and tunnel.poll() is None:
                if there.answers():
                    self.tunnel, self.source, self.label, self.error = tunnel, there, name, ""
                    return True
                time.sleep(0.3)
            if tunnel.poll() is None:
                tunnel.terminate()
                self.error = f"{name}: no answer"
            else:
                tail = (tunnel.stderr.read() or b"").decode("utf-8", "replace").strip().splitlines() if tunnel.stderr else []
                self.error = f"{name}: {tail[-1] if tail else 'ssh ended'}"[:200]
        self.source = None
        return False

    def close(self) -> None:
        if self.tunnel and self.tunnel.poll() is None:
            self.tunnel.terminate()
            try:
                self.tunnel.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.tunnel.kill()
        self.tunnel = None
        if not self.fixed:
            self.source = None


def config_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "renbode"


def cache_dir() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "renbode"


def load_config() -> dict:
    try:
        data = json.loads((config_dir() / "tui.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(config: dict) -> None:
    try:
        config_dir().mkdir(parents=True, exist_ok=True)
        (config_dir() / "tui.json").write_text(json.dumps(config, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    except OSError:
        pass


def parse_time(text: str | None) -> float:
    try:
        return datetime.fromisoformat(text).timestamp() if text else 0.0
    except ValueError:
        return 0.0


# ---- voice ---------------------------------------------------------------------------------------
ESPEAK_VOICE = {"zh": "cmn", "pt": "pt-br"}


SOUND_PATH = re.compile(r"^audio/(?:alerts|test|read)/[A-Za-z0-9][A-Za-z0-9._-]{0,80}\.(mp3|wav)$")
# Programs that can play a sound file, in the order they are tried. The options keep a player from
# opening a window, waiting for keys, or staying open at the end whatever its own settings say.
PLAYERS = (
    ("mpv", ["--no-video", "--no-input-terminal", "--msg-level=all=error", "--force-window=no", "--audio-display=no",
             "--keep-open=no", "--loop-file=no", "--idle=no"], ("mp3", "wav")),
    ("ffplay", ["-nodisp", "-autoexit", "-loglevel", "error"], ("mp3", "wav")),
    ("pw-play", [], ("mp3", "wav")),
    ("paplay", [], ("mp3", "wav")),
    ("mpg123", ["-q"], ("mp3",)),
    ("aplay", ["-q"], ("wav",)),
)


def found_players() -> list[tuple]:
    return [(name, options, kinds) for name, options, kinds in PLAYERS if shutil.which(name)]


def sound_seconds(data: bytes) -> float | None:
    """How long a WAV or MP3 file plays, or None when that cannot be read from it."""
    try:
        if data[:4] == b"RIFF":
            with wave.open(io.BytesIO(data)) as handle:
                return handle.getnframes() / handle.getframerate()
        at = 0
        if data[:3] == b"ID3" and len(data) > 10:
            at = 10 + ((data[6] & 0x7F) << 21 | (data[7] & 0x7F) << 14 | (data[8] & 0x7F) << 7 | (data[9] & 0x7F))
        end = min(len(data) - 4, at + 4096)
        while at < end and not (data[at] == 0xFF and data[at + 1] & 0xE0 == 0xE0):
            at += 1
        if at >= end:
            return None
        version, layer = (data[at + 1] >> 3) & 3, (data[at + 1] >> 1) & 3   # 3: MPEG-1, 2: MPEG-2, 0: MPEG-2.5; layer 1: III
        rate_place, bits_place = (data[at + 2] >> 2) & 3, data[at + 2] >> 4
        if version == 1 or layer != 1 or rate_place == 3 or bits_place in (0, 15):
            return None
        rate = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}[version][rate_place]
        kbits = ((32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320) if version == 3
                 else (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160))[bits_place - 1]
        mono = data[at + 3] >> 6 == 3
        tag = at + 4 + ((17 if mono else 32) if version == 3 else (9 if mono else 17))
        if data[tag:tag + 4] in (b"Xing", b"Info") and data[tag + 7] & 1:   # the encoder wrote how many frames there are
            frames = int.from_bytes(data[tag + 8:tag + 12], "big")
            if frames:
                return frames * (1152 if version == 3 else 576) / rate
        return (len(data) - at) * 8 / (kbits * 1000)
    except (IndexError, ValueError, EOFError, wave.Error, ZeroDivisionError):
        return None


EARLY = "ended at once: nothing was played"


def play_bytes(players: list[tuple], data: bytes, ending: str, timeout: float = 90, started=None, stopped=None) -> list[tuple[str, int | None, str, float, bool]]:
    """Plays a sound with the first program that manages it. Returns what every program tried did:
    (name, exit code or None when it did not start or did not end, the last line it said, seconds,
    whether it played the sound). A program that reports success but ends long before the sound
    is over has played nothing (some do that when they find no sound output), so the next is tried.
    `started` is told the running player (so that it can be ended), `stopped` says whether it was."""
    tried: list[tuple[str, int | None, str, float, bool]] = []
    length = sound_seconds(data)
    folder = cache_dir() / "sound"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        file = folder / f"alert-{os.getpid()}.{ending}"
        file.write_bytes(data)
    except OSError as exc:
        return [("", None, f"{type(exc).__name__}: {exc}"[:160], 0.0, False)]
    try:
        for name, options, kinds in players:
            if ending not in kinds:
                continue
            began = time.monotonic()
            try:
                player = subprocess.Popen([name, *options, str(file)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)  # noqa: S603
            except OSError as exc:
                tried.append((name, None, f"{type(exc).__name__}: {exc}"[:160], time.monotonic() - began, False))
                continue
            if started:
                started(player)
            try:
                output, _ = player.communicate(timeout=max(timeout, (length or 0) + 30))
            except subprocess.TimeoutExpired:
                player.kill()
                player.communicate()
                tried.append((name, None, "did not end", time.monotonic() - began, False))
                continue
            seconds = time.monotonic() - began
            if stopped and stopped():
                tried.append((name, player.returncode, "stopped", seconds, True))
                break
            said = output.decode("utf-8", "replace").strip().splitlines()
            early = player.returncode == 0 and length is not None and length >= 1 and seconds < length * 0.5
            tried.append((name, player.returncode, EARLY if early else (said[-1] if said else "")[:160], seconds, player.returncode == 0 and not early))
            if tried[-1][4]:
                break
    finally:
        file.unlink(missing_ok=True)
    return tried


def hide(text: str, servers: list[str]) -> str:
    """The text without the server's address or account name."""
    for name in servers:
        parts = {name} | set(re.split(r"[@:\[\]]", name))
        for part in sorted((p for p in parts if len(p) >= 3), key=len, reverse=True):
            text = text.replace(part, "•••")
    return text


class Voice:
    """Says alerts one after another: a sound file the server made when there is one and a
    program here can play it, else the text with whatever speech program is installed."""

    def __init__(self):
        self.engine = next((name for name in ("spd-say", "espeak-ng", "espeak", "say") if shutil.which(name)), None)
        self.players = found_players()
        self.jobs: queue.Queue[tuple] = queue.Queue()
        self.on = False
        self.problem: tuple[str, str] | None = None   # why the last sound file was not heard: ("fetch" or "play", program)
        self.player: subprocess.Popen | None = None
        self.reading = False                          # a reading somebody asked for is being played
        self.halt = False
        threading.Thread(target=self._work, daemon=True).start()

    def can_play(self, path: str) -> bool:
        return bool(SOUND_PATH.match(path)) and any(path.rsplit(".", 1)[-1] in kinds for _, _, kinds in self.players)

    def say(self, text: str, lang: str) -> None:
        if self.on and text.strip():
            if self.reading:
                self.stop()   # news comes before a reading somebody asked for
            self.jobs.put(("say", text, lang))

    def play(self, source: "Source", path: str, instead: list[tuple[str, str]]) -> None:
        """Plays the server's file; if that does not work, says `instead` (text, language)."""
        if self.on:
            if self.reading:
                self.stop()   # news comes before a reading somebody asked for
            self.jobs.put(("play", source, path, instead))

    def read(self, source: "Source", path: str) -> None:
        """Plays a reading somebody asked for (the briefing, a report), whether alerts are spoken or not."""
        self.reading = True
        self.jobs.put(("read", source, path))

    def stop(self) -> None:
        """Ends what is being played and forgets what was waiting."""
        try:
            while True:
                self.jobs.get_nowait()
        except queue.Empty:
            pass
        self.halt = True
        player = self.player
        if player is not None and player.poll() is None:
            player.terminate()
        self.reading = False

    def _speak(self, text: str, lang: str) -> None:
        if self.engine == "spd-say":
            command = ["spd-say", "-w", "-l", lang, "--", text]
        elif self.engine in ("espeak-ng", "espeak"):
            command = [self.engine, "-v", ESPEAK_VOICE.get(lang, lang), "--", text]
        elif self.engine == "say":
            command = ["say", "--", text]
        else:
            return
        try:
            subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90, check=False)
        except (OSError, subprocess.SubprocessError):
            pass

    def _play(self, source: "Source", path: str) -> bool:
        if not self.can_play(path):
            return False
        self.halt = False
        try:
            data = source.read(f"data/{path}", timeout=20)
        except (OSError, ValueError, urllib.error.URLError):
            data = b""
        if self.halt:
            return True   # stopped while it was being fetched
        if len(data) < 500:
            self.problem = ("fetch", "")
            return False
        tried = play_bytes(self.players, data, path.rsplit(".", 1)[-1], started=lambda player: setattr(self, "player", player), stopped=lambda: self.halt)
        self.player = None
        if tried and tried[-1][4]:
            self.problem = None
            return True
        self.problem = ("play", tried[-1][0] if tried else "")
        return False

    def _work(self) -> None:
        while True:
            job = self.jobs.get()
            if job[0] == "read":
                self._play(job[1], job[2])
                self.reading = not self.jobs.empty() and self.reading
                continue
            if not self.on:
                continue
            if job[0] == "say":
                self._speak(job[1], job[2])
            elif not self._play(job[1], job[2]):
                for text, lang in job[3]:
                    self._speak(text, lang)


# ---- the app -------------------------------------------------------------------------------------
class App:
    def __init__(self, link: Link, config: dict, lang: str, voice_on: bool):
        self.link = link
        self.config = config
        self.lang = lang
        self.data: dict | None = None
        self.state = "connecting"      # connecting, live, offline
        self.lock = threading.Lock()
        self.fresh = threading.Event()
        self.globe = Globe()
        self.voice = Voice()
        self.voice.on = voice_on
        self.show_server = bool(config.get("show_server"))
        self.voice_kind = str(config.get("voice_kind") or "auto")   # auto, a server voice's id, or device
        self.no_sound_until = 0.0       # until then the Voice row says that the selected item has no reading yet
        self.mode = 1                   # 0 briefing, 1 reports, 2 conflicts
        self.pick = [0, 0, 0]           # selected row of the reports and conflicts lists
        self.list_top = [0, 0, 0]
        self.detail_scroll = 0
        self.only = ""                  # "" for the full layout, "globe" or "detail" for one thing on the whole screen
        self.show_planes = bool(config.get("planes", True))
        self.rotate = bool(config.get("rotate", True))
        self.target: tuple[float, float] | None = None
        self.hold_until = 0.0           # no slow rotation before this time (somebody is looking at a place)
        self.flash: tuple[str, float] | None = None
        self.bell = False
        self.first = True
        self.last_brief: str | None = None
        self.pending: dict[str, float] = {}
        self.heard = self._load_heard()
        self.links: list[str] = []
        self.single = False             # True while the terminal is too small for list and detail together

    # -- words --
    def t(self, key: str) -> str:
        return TEXT.get(self.lang, TEXT["en"]).get(key) or TEXT["en"][key]

    def ago(self, stamp: str) -> str:
        seconds = max(0.0, time.time() - parse_time(stamp))
        if seconds < 5400:
            return self.t("min").format(n=max(1, round(seconds / 60)))
        if seconds < 129600:
            return self.t("hour").format(n=round(seconds / 3600))
        return self.t("day").format(n=round(seconds / 86400))

    def title(self, item: dict) -> tuple[str, bool]:
        text = None if self.lang == "en" else (item.get("titles") or {}).get(self.lang)
        return (text, True) if text else (item.get("title", ""), False)

    def country(self, code: str) -> str:
        names = ((self.data or {}).get("stories", {}).get("countries", {}).get(code) or {}).get("names", {})
        return names.get(self.lang) or names.get("en") or code

    def remember(self) -> None:
        self.config.update({"lang": self.lang, "voice": self.voice.on, "planes": self.show_planes, "rotate": self.rotate,
                            "voice_kind": self.voice_kind})
        save_config(self.config)

    # -- alerts --
    def _load_heard(self) -> set[str]:
        try:
            return set(json.loads((cache_dir() / "heard.json").read_text()))
        except (OSError, ValueError):
            return set()

    def _save_heard(self) -> None:
        try:
            cache_dir().mkdir(parents=True, exist_ok=True)
            (cache_dir() / "heard.json").write_text(json.dumps(sorted(self.heard)[-300:]))
        except OSError:
            pass

    # -- the server's address stays off the screen unless asked for (screens get recorded and shared) --
    def server_text(self) -> str:
        if self.show_server:
            return self.link.label or "–"
        if self.link.source is None:
            return "–"
        if self.link.tunnel is not None:
            return "SSH"
        if self.link.fixed:
            return "URL" if self.link.fixed.remote else "–"
        return "localhost"

    def private(self, text: str) -> str:
        return text if self.show_server else hide(text, self.link.servers)

    # -- which voice says an alert --
    def offered(self, data: dict | None = None) -> list[str]:
        """Ids of the server's voices that speak the current language."""
        voices = (data if data is not None else self.data or {}).get("voices") or []
        return [v["id"] for v in voices if isinstance(v, dict) and self.lang in (v.get("languages") or [])]

    def sound_for(self, alert: dict, data: dict | None = None) -> tuple[str | None, bool]:
        """The server's sound file for this alert (the chosen voice's when it has one, else another
        server voice's), and whether such a file may still be on its way."""
        offered = self.offered(data)
        if self.voice_kind == "device" or not offered or not self.voice.players:
            return None, False
        wanted = self.voice_kind if self.voice_kind in offered else offered[0]
        for voice in [wanted] + [other for other in offered if other != wanted]:
            path = ((alert.get("audio") or {}).get(voice) or {}).get(self.lang)
            if isinstance(path, str) and self.voice.can_play(path):
                return path, True
        return None, True

    def kind_text(self) -> str:
        offered = self.offered()
        kind = self.voice_kind if self.voice_kind in offered or self.voice_kind in ("auto", "device") else "auto"
        return TEXT[self.lang].get(f"kind_{kind}", kind)

    def trial_sound(self) -> str | None:
        """A sound file for hearing the chosen voice now: its fixed sentence, else the newest alert
        the server has spoken, else another server voice's sentence."""
        offered = self.offered()
        if self.voice_kind == "device" or not offered or not self.voice.players:
            return None
        tests = {v.get("id"): (v.get("test") or {}).get(self.lang) for v in (self.data or {}).get("voices") or [] if isinstance(v, dict)}
        wanted = self.voice_kind if self.voice_kind in offered else offered[0]
        own = tests.get(wanted)
        if isinstance(own, str) and self.voice.can_play(own):
            return own
        for alert in (self.data or {}).get("alerts", []):
            path = self.sound_for(alert)[0]
            if path:
                return path
        return next((path for path in (tests.get(voice) for voice in offered) if isinstance(path, str) and self.voice.can_play(path)), None)

    def reading_for_selected(self) -> str | None:
        """The server's reading of what is selected: the briefing in the briefing view, the
        selected report in the reports view; in the chosen voice, else in another server voice."""
        data = self.data or {}
        listen = data.get("listen") or {}
        sounds, lang = None, self.lang
        if self.mode == 0:
            brief = data.get("briefing") or {}
            entry = listen.get("briefing") or {}
            if entry.get("id") and entry.get("id") == brief.get("id"):
                sounds = entry.get("audio")
            lang = self.lang if self.lang in (brief.get("texts") or {}) else "en"
        elif self.mode == 1 and self.stories():
            story = self.stories()[min(self.pick[1], len(self.stories()) - 1)]
            sounds = (listen.get("stories") or {}).get(story.get("id"))
            lang = self.lang if self.lang == "en" or (story.get("titles") or {}).get(self.lang) else "en"
        if not isinstance(sounds, dict) or not self.voice.players:
            return None
        have = [voice for voice, by_lang in sounds.items() if isinstance(by_lang, dict) and isinstance(by_lang.get(lang), str) and self.voice.can_play(by_lang[lang])]
        order = [voice for voice in [v.get("id") for v in data.get("voices") or [] if isinstance(v, dict)] if voice in have]
        wanted = self.voice_kind if self.voice_kind in have else (order[0] if order else (have[0] if have else None))
        return sounds[wanted][lang] if wanted else None

    def listen(self) -> None:
        """The p key: reads the selected item aloud, or stops the reading."""
        if self.voice.reading:
            self.voice.stop()
            return
        sound = self.reading_for_selected()
        if sound and self.link.source is not None:
            self.voice.problem = None
            self.voice.read(self.link.source, sound)
        else:
            self.no_sound_until = time.time() + 5

    def try_voice(self) -> None:
        """Lets the chosen voice be heard at once."""
        words = (f"{self.t('voice')} {self.t('on')}", self.lang)
        sound = self.trial_sound()
        if sound and self.link.source is not None:
            self.voice.play(self.link.source, sound, [words])
        else:
            self.voice.say(*words)

    def next_kind(self) -> None:
        kinds = ["auto"] + self.offered() + ["device"]
        here = kinds.index(self.voice_kind) if self.voice_kind in kinds else 0
        self.voice_kind = kinds[(here + 1) % len(kinds)]
        self.voice.problem = None
        self.remember()
        if self.voice.on:
            self.try_voice()

    def handle_news(self, data: dict) -> None:
        """New breaking reports: say them, ring, and turn the globe to where they happened."""
        now = time.time()
        fresh = [a for a in data["alerts"] if a["story_id"] not in self.heard and now - parse_time(a.get("time")) < ALERT_MAX_AGE]
        fresh.sort(key=lambda a: parse_time(a.get("time")))
        chosen = fresh[-2:] if self.first else fresh[-4:]
        for alert in chosen:
            text, translated = self.title(alert)
            if self.voice.on and self.lang != "en" and not translated:
                since = self.pending.setdefault(alert["story_id"], now)
                if now - since < 240:
                    continue  # the translation usually arrives a moment after the alert
            sound, expected = self.sound_for(alert, data)
            if self.voice.on and expected and not sound:
                since = self.pending.setdefault(alert["story_id"], now)
                if now - since < 150:
                    continue  # the server is still making this alert's sound file
            self.pending.pop(alert["story_id"], None)
            self.heard.add(alert["story_id"])
            if translated or self.lang == "en":
                tail = f" {self.t('outlets').format(n=alert['outlets'])}" if (alert.get("outlets") or 0) >= 2 else ""
                words = [(f"{self.t('breaking')}. {text}.{tail}", self.lang)]
            else:
                words = [(self.t("breaking") + ".", self.lang), (alert["title"], "en")]
            if sound:
                self.voice.play(self.link.source, sound, words)
            else:
                for line, language in words:
                    self.voice.say(line, language)
            if not self.first or self.voice.on:
                self.bell = self.bell or not (self.voice.on and (self.voice.engine or sound))
                place = next((c for c in alert.get("countries") or [] if c in data["stories"].get("countries", {})), None)
                if place:
                    entry = data["stories"]["countries"][place]
                    self.target = (entry["lon"], entry["lat"])
                    self.flash = (place, now + 20)
                    self.hold_until = now + 45
        for alert in fresh:
            if alert not in chosen:
                self.heard.add(alert["story_id"])
        self._save_heard()
        brief = data.get("briefing")
        if brief and self.last_brief and brief.get("id") != self.last_brief:
            doc = brief["texts"].get(self.lang) or brief["texts"].get("en")
            if doc:
                self.voice.say(self.t("new_briefing"), self.lang)
                self.voice.say(doc.get("headline", ""), self.lang if self.lang in brief["texts"] else "en")
        if brief:
            self.last_brief = brief.get("id")
        self.first = False

    def load_once(self) -> bool:
        try:
            if not self.link.ready() and not self.link.connect():
                self.state = "offline"
                return False
            data = self.link.source.load_all()  # type: ignore[union-attr]
        except (OSError, ValueError, KeyError, AttributeError, urllib.error.URLError):
            self.state = "offline"
            if not self.link.fixed:
                self.link.close()
            return False
        with self.lock:
            self.data, self.state = data, "live"
            self.handle_news(data)
        return True

    def poll(self) -> None:
        """Background thread: reach the server, then read its files every half minute."""
        while True:
            ok = self.load_once()
            self.fresh.set()
            time.sleep(REFRESH_SECONDS if ok else 8)

    # -- what is selected --
    def stories(self) -> list[dict]:
        return (self.data or {}).get("stories", {}).get("stories", [])

    def conflicts(self) -> list[dict]:
        return (self.data or {}).get("conflicts", [])

    def selected_codes(self) -> list[str]:
        if self.mode == 2 and self.conflicts():
            return self.conflicts()[min(self.pick[2], len(self.conflicts()) - 1)].get("countries", [])
        if self.stories():
            return self.stories()[min(self.pick[1], len(self.stories()) - 1)].get("countries", [])
        return []

    # -- drawing: the globe --
    def draw_globe(self, screen: Screen, x0: int, y0: int, cols: int, rows: int, now: float, labels: bool) -> None:
        if cols < 4 or rows < 2:
            return
        for row, text in enumerate(self.globe.render(cols, rows)):
            screen.put(x0, y0 + row, text, NORMAL)
        data = self.data
        if not data:
            return
        air = data.get("aircraft")
        frozen = bool(air) and now - parse_time(air.get("generated_at")) > STALE_AIRCRAFT
        if air and self.show_planes:
            for plane in air.get("aircraft", []):
                lon, lat = move_on(plane, now, frozen)
                here = self.globe.project(lon, lat, cols, rows)
                if not here or not (0 <= int(here[0]) < cols and 0 <= int(here[1]) < rows):
                    continue
                glyph = "·"
                heading = plane.get("heading")
                if heading is not None and not plane.get("on_ground"):
                    # Which way it points on the screen: project a point half a degree ahead of it.
                    ahead = self.globe.project(lon + math.sin(heading * RAD) * 0.5 / max(0.2, math.cos(lat * RAD)),
                                               lat + math.cos(heading * RAD) * 0.5, cols, rows)
                    if ahead:
                        angle = math.degrees(math.atan2(ahead[0] - here[0], -(ahead[1] - here[1]) * 2)) % 360
                        glyph = ARROWS[int((angle + 22.5) // 45) % 8]
                screen.put(x0 + int(here[0]), y0 + int(here[1]), glyph, BOLD_REVERSE if plane.get("emergency") else DIM if frozen else BOLD)
        hot: dict[str, list] = {}
        order = {"low": 1, "medium": 2, "high": 3}
        for story in data["stories"]["stories"]:
            for code in story.get("countries", []):
                entry = hot.setdefault(code, [0, 0])
                entry[0] += story.get("report_count") or 1
                entry[1] = max(entry[1], order.get(story.get("priority"), 1))
        chosen = set(self.selected_codes())
        dots: list[tuple[int, int, str, int, int]] = []
        for code, (count, rank) in sorted(hot.items(), key=lambda pair: (-pair[1][1], -pair[1][0])):
            place = data["stories"].get("countries", {}).get(code)
            here = self.globe.project(place["lon"], place["lat"], cols, rows) if place else None
            if here and 0 <= int(here[0]) < cols and 0 <= int(here[1]) < rows:
                dots.append((int(here[0]), int(here[1]), code, count, rank))
        for col, row, code, _count, rank in dots:
            blink = self.flash and self.flash[0] == code and now < self.flash[1] and int(now * 2) % 2 == 0
            mark = "◉" if blink or code in chosen else ("●", "◐", "○")[3 - rank]
            screen.put(x0 + col, y0 + row, mark, BOLD)
        if not labels:
            return
        taken: list[tuple[int, int, int]] = []
        for col, row, code, count, rank in dots:  # names go where they cover neither another name nor a dot
            name = f" {self.country(code)} {count} "
            c0, c1 = col + 1, col + 1 + text_width(name)
            if c1 > cols or any(r == row and c0 < b and c1 > a for r, a, b in taken) or any(r == row and c0 <= c < c1 for c, r, *_ in dots):
                continue
            screen.put(x0 + c0, y0 + row, name, BOLD if rank == 3 else NORMAL)
            taken.append((row, c0 - 1, c1 + 1))

    # -- drawing: text blocks --
    def telemetry(self, now: float) -> list[tuple[str, str, int]]:
        """Label, value and style of each line beside the globe."""
        data = self.data
        stale = bool(data) and now - parse_time(data["stories"].get("generated_at")) > STALE_NEWS
        cut = bool(data) and data["stories"].get("sources_reached") == 0 and (data["stories"].get("sources_total") or 0) > 0
        if self.state != "live":
            state, style = self.t(self.state), BOLD_REVERSE if self.state == "offline" else NORMAL
        elif stale or cut:
            state, style = self.t("stale"), BOLD_REVERSE
        else:
            state, style = self.t("live"), BOLD
        rows = [(self.t("status"), state, style), ("UTC", datetime.fromtimestamp(now, timezone.utc).strftime("%H:%M:%S"), NORMAL)]
        if data:
            stories = data["stories"]["stories"]
            air = data.get("aircraft")
            lost = bool(air) and now - parse_time(air.get("generated_at")) > STALE_AIRCRAFT
            rows += [
                (self.t("breaking"), str(sum(1 for s in stories if s.get("priority") == "high")), BOLD),
                (self.t("events"), str(len(stories)), NORMAL),
                (self.t("aircraft"), (str(len(air.get("aircraft", []))) if air else "–") + (f" ({self.t('lost')})" if lost else "")
                 + ("" if self.show_planes else f" [{self.t('off')}]"), NORMAL),
                (self.t("sources"), f"{data['stories'].get('sources_reached', '–')}/{data['stories'].get('sources_total', '–')}", NORMAL),
            ]
        voice = self.t("on") if self.voice.on else self.t("off")
        if self.voice.on:
            uses_server = self.voice_kind != "device" and bool(self.offered()) and bool(self.voice.players)
            voice += f" · {self.kind_text() if uses_server or self.voice_kind == 'device' else TEXT[self.lang]['kind_device']}"
            if not uses_server and not self.voice.engine:
                voice += f" ({self.t('no_player') if self.offered() and self.voice_kind != 'device' else self.t('no_engine')})"
            elif uses_server and self.voice.problem:
                kind, program = self.voice.problem
                voice += f" ({self.t('sound_fetch') if kind == 'fetch' else self.t('sound_play').format(name=program or '?')})"
        if self.voice.reading:
            voice += " ▶"
        elif time.time() < self.no_sound_until:
            voice += f" ({self.t('no_sound')})"
        east = f"{abs(self.globe.lon):.0f}°{'E' if self.globe.lon >= 0 else 'W'}"
        north = f"{abs(self.globe.lat):.0f}°{'N' if self.globe.lat >= 0 else 'S'}"
        rows += [
            (self.t("voice"), voice, NORMAL),
            (self.t("language"), LANG_NAMES[self.lang], NORMAL),
            (self.t("rotation"), self.t("on") if self.rotate else self.t("off"), NORMAL),
            (self.t("centre"), f"{north} {east}", NORMAL),
            (self.t("server"), self.server_text(), DIM),
        ]
        return rows

    def brief_lines(self, width: int) -> list[tuple[str, int]]:
        brief = (self.data or {}).get("briefing")
        doc = (brief or {}).get("texts", {}).get(self.lang) or (brief or {}).get("texts", {}).get("en")
        if not doc:
            return [(self.t("none") if self.data else self.t(self.state), DIM)]
        lines: list[tuple[str, int]] = [(self.ago(brief.get("generated_at", "")), DIM), ("", NORMAL)]
        lines += [(part, BOLD) for part in wrap(doc.get("headline", ""), width)]
        names = {s["id"]: s for s in self.stories()}
        for section in doc.get("sections", []):
            lines.append(("", NORMAL))
            if section.get("title"):
                lines += [(part, BOLD) for part in wrap(section["title"], width)]
            lines += [(part, NORMAL) for part in wrap(section.get("text", ""), width)]
            cited = [names[i]["sources"][0]["name"] for i in section.get("story_ids", []) if i in names and names[i].get("sources")]
            if cited:
                lines += [(part, DIM) for part in wrap(" · ".join(cited), width)]
        return lines

    def detail_lines(self, width: int) -> tuple[str, list[tuple[str, int]]]:
        """Title and lines of the detail panel for what is selected."""
        if self.mode == 0:
            return self.t("briefing"), self.brief_lines(width)
        if not self.data:
            lines = [(self.t(self.state), DIM)]
            if self.state == "offline" and not self.link.fixed:
                if self.link.error:
                    lines += [("", NORMAL), (self.t("ssh_failed"), NORMAL)] + [(part, DIM) for part in wrap(self.private(self.link.error), width)]
                if not self.link.servers:
                    lines += [("", NORMAL)] + [(part, NORMAL) for part in wrap(self.t("no_server"), width)]
            return self.t("detail"), lines
        lines: list[tuple[str, int]] = []
        label = max(text_width(self.t(k)) for k in ("place", "updated", "support", "sources", "reports"))

        def field(name: str, value: str) -> None:
            first = True
            for part in wrap(value, max(8, width - label - 3)):
                lines.append(((pad(name, label) + " : " if first else " " * (label + 3)) + part, NORMAL))
                first = False

        if self.mode == 1:
            stories = self.stories()
            if not stories:
                return self.t("detail"), [(self.t("none"), DIM)]
            story = stories[min(self.pick[1], len(stories) - 1)]
            text, translated = self.title(story)
            lines += [(part, BOLD) for part in wrap(text, width)]
            if translated:
                lines += [(part, DIM) for part in wrap(story["title"], width)]
            lines.append(("", NORMAL))
            cred = story.get("credibility", {})
            score = int(cred.get("score", 0))
            field(self.t("place"), ", ".join(self.country(c) for c in story.get("countries", [])) or "–")
            field(self.t("updated"), self.ago(story.get("updated", "")))
            field(self.t("support"), f"{score:3d} [{'#' * round(score / 10)}{'-' * (10 - round(score / 10))}]")
            field(self.t("sources"), ", ".join(s["name"] for s in story.get("sources", [])) or "–")
            field(self.t("reports"), str(story.get("report_count", 1)))
            reports = story.get("reports") or []
            if len(reports) > 1:
                lines += [("", NORMAL), (self.t("all"), BOLD)]
                for report in reports:
                    parts = wrap(f"{report['title']} ({report['source']}, {self.ago(report.get('published', ''))})", width - 2)
                    lines += [(("· " if n == 0 else "  ") + part, DIM) for n, part in enumerate(parts)]
            return self.t("detail"), lines
        conflicts = self.conflicts()
        if not conflicts:
            return self.t("detail"), [(self.t("none"), DIM)]
        conflict = conflicts[min(self.pick[2], len(conflicts) - 1)]
        name = (conflict.get("names") or {}).get(self.lang) or (conflict.get("names") or {}).get("en", "")
        lines += [(part, BOLD) for part in wrap(name + (f" [{self.t('auto')}]" if conflict.get("status") == "auto" else ""), width)]
        lines.append(("", NORMAL))
        field(self.t("place"), ", ".join(self.country(c) for c in conflict.get("countries", [])) or "–")
        field(self.t("reports"), str(conflict.get("report_count") or conflict.get("story_count") or 0))
        stories = {s["id"]: s for s in self.stories()}
        for row in conflict.get("timeline", []):
            text, _ = self.title(stories.get(row["story_id"], {"title": row.get("title", "")}))
            lines.append(("", NORMAL))
            lines.append((f"{PRIORITY_MARK.get(row.get('priority'), '○')} {self.ago(row.get('time', ''))}", DIM))
            lines += [("  " + part, NORMAL) for part in wrap(text, width - 2)]
        if not conflict.get("timeline"):
            lines += [("", NORMAL), (self.t("none"), DIM)]
        return self.t("detail"), lines

    def draw_list(self, screen: Screen, x: int, y: int, width: int, height: int) -> None:
        """The reports list, or the conflicts list, with the selected row reversed."""
        inner_w, inner_h = width - 2, height - 2
        self.links = []
        which = 2 if self.mode == 2 else 1
        rows: list[str] = []
        if which == 1:
            stories = self.stories()
            for n, story in enumerate(stories, 1):
                self.links.append((story.get("sources") or [{}])[0].get("url", ""))
                tail = f" │ {len(story.get('sources', [])):>2} │ {story.get('report_count', 1):>3} │ {pad(self.ago(story.get('updated', '')), 9, True)}"
                if inner_w < 60:
                    tail = f" │ {story.get('report_count', 1):>3}"
                head = f"{n:>2} {PRIORITY_MARK.get(story.get('priority'), '○')} "
                rows.append(head + pad(self.title(story)[0], inner_w - text_width(head) - text_width(tail)) + tail)
            title = f"{self.t('reports')} ({len(stories)})"
        else:
            conflicts = self.conflicts()
            most = max([1] + [c.get("report_count") or c.get("story_count") or 0 for c in conflicts])
            for n, conflict in enumerate(conflicts, 1):
                count = conflict.get("report_count") or conflict.get("story_count") or 0
                name = (conflict.get("names") or {}).get(self.lang) or (conflict.get("names") or {}).get("en", "")
                if conflict.get("status") == "auto":
                    name += f" [{self.t('auto')}]"
                bar = round(10 * count / most)
                tail = f" │ {count:>4} │ {'#' * bar}{'-' * (10 - bar)}" if inner_w >= 50 else f" │ {count:>4}"
                head = f"{n:>2} "
                rows.append(head + pad(name, inner_w - text_width(head) - text_width(tail)) + tail)
            title = f"{self.t('conflicts')} ({len(conflicts)})"
        self.pick[which] = max(0, min(self.pick[which], len(rows) - 1))
        top = self.list_top[which]
        if self.pick[which] < top:
            top = self.pick[which]
        elif self.pick[which] >= top + inner_h:
            top = self.pick[which] - inner_h + 1
        self.list_top[which] = top = max(0, min(top, max(0, len(rows) - inner_h)))
        left = len(rows) - top - inner_h
        screen.frame(x, y, width, height, title.upper(), f"( {self.t('more').format(n=left)} )" if left > 0 else "")
        if not rows:
            screen.put(x + 2, y + 1, clip(self.t("none") if self.data else self.t(self.state), inner_w - 2), DIM)
        for row in range(inner_h):
            index = top + row
            if index >= len(rows):
                break
            chosen = index == self.pick[which] and self.mode != 0
            screen.put(x + 1, y + 1 + row, rows[index], BOLD_REVERSE if chosen else NORMAL, max_width=inner_w)

    def draw_detail(self, screen: Screen, x: int, y: int, width: int, height: int) -> None:
        inner_w, inner_h = width - 4, height - 2
        title, lines = self.detail_lines(inner_w)
        self.detail_scroll = max(0, min(self.detail_scroll, max(0, len(lines) - inner_h)))
        left = len(lines) - self.detail_scroll - inner_h
        screen.frame(x, y, width, height, title.upper(), f"( {self.t('more').format(n=left)} )" if left > 0 else "")
        for row in range(inner_h):
            index = self.detail_scroll + row
            if index >= len(lines):
                break
            screen.put(x + 2, y + 1 + row, lines[index][0], lines[index][1], max_width=inner_w)

    def draw_breaking(self, screen: Screen, x: int, y: int, width: int, now: float) -> None:
        alerts = (self.data or {}).get("alerts", [])
        screen.frame(x, y, width, 3, self.t("breaking").upper())
        if not alerts:
            screen.put(x + 2, y + 1, "–", DIM)
            return
        index = int(now // 7) % len(alerts)
        alert = alerts[index]
        tail = f"{self.ago(alert.get('time', ''))}  {index + 1}/{len(alerts)}"
        screen.put(x + 2, y + 1, clip(self.title(alert)[0], width - 6 - text_width(tail)), BOLD)
        screen.put(x + width - 2 - text_width(tail), y + 1, tail, DIM)

    def draw_top(self, screen: Screen, x: int, y: int, width: int, height: int, now: float) -> None:
        """One frame with the globe, the numbers beside it and, where there is room, the briefing."""
        screen.frame(x, y, width, height, "RENBODE")
        rows = height - 2
        inner = width - 4
        globe_cols = min(rows * 2, inner) if inner >= 40 else 0
        if globe_cols:
            self.draw_globe(screen, x + 2, y + 1, globe_cols, rows, now, labels=False)
        left = x + 2 + globe_cols + (2 if globe_cols else 0)
        lines = self.telemetry(now)
        label = max(text_width(name) for name, _, _ in lines)
        value = max(text_width(text) for _, text, _ in lines[:-1])
        room = x + width - 2 - left
        # The server's name is shown whole when the frame is wide enough to keep the briefing beside it.
        whole = min(text_width(lines[-1][1]), 32)
        if room - (label + 3 + max(value, whole)) >= 40:
            value = max(value, whole)
        block = min(label + 3 + max(value, 12), room)
        if block < 16:
            return
        start = y + 1 + max(0, (rows - len(lines)) // 2)
        for n, (name, text, style) in enumerate(lines[:rows]):
            screen.put(left, start + n, pad(name, label), DIM)
            screen.put(left + label, start + n, " : ", DIM)
            screen.put(left + label + 3, start + n, clip(text, block - label - 3), style)
        text_x = left + block + 3
        text_w = x + width - 2 - text_x
        if text_w >= 30:
            for row in range(y + 1, y + 1 + rows):
                screen.put(text_x - 2, row, "┆", DIM)
            for n, (text, style) in enumerate(self.brief_lines(text_w)[:rows]):
                screen.put(text_x, y + 1 + n, text, DIM if style == NORMAL else style, max_width=text_w)

    def draw(self, screen: Screen, now: float) -> None:
        """Lays the parts out for the size of the terminal."""
        screen.clear()
        self.single = False
        width, height = screen.width, screen.height
        if width < 30 or height < 8:
            screen.put(0, 0, clip(f"Renbode: {self.t(self.state)}", width), BOLD)
            return
        help_row = 1 if height >= 16 else 0
        body = height - help_row
        if help_row:
            screen.put(1, height - 1, clip(self.t("help").replace("  q ", "  p ▶  q "), width - 2), DIM)
        if self.only == "globe":
            screen.frame(0, 0, width, body, "RENBODE")
            self.draw_globe(screen, 1, 1, width - 2, body - 2, now, labels=True)
            return
        if self.only == "detail":
            self.draw_detail(screen, 0, 0, width, body)
            return
        # The top frame gets taller with the terminal; a short terminal has none.
        top = 18 if body >= 44 else 14 if body >= 34 else 11 if body >= 24 else 0
        if top and width < 46:
            top = 0
        y = 0
        if top:
            self.draw_top(screen, 0, 0, width, top, now)
            y = top
        else:
            state = self.t(self.state) if self.state != "live" else self.t("live")
            x = screen.put(1, 0, "Renbode", BOLD)
            x = screen.put(x + 2, 0, state, BOLD_REVERSE if self.state == "offline" else NORMAL)
            screen.put(x + 2, 0, datetime.fromtimestamp(now, timezone.utc).strftime("%H:%M:%S UTC"), DIM)
            y = 1
        self.draw_breaking(screen, 0, y, width, now)
        y += 3
        rest = body - y
        if rest < 4:
            return
        if width >= 100:                      # list and detail side by side
            list_w = max(44, int(width * 0.46))
            self.draw_list(screen, 0, y, list_w, rest)
            self.draw_detail(screen, list_w, y, width - list_w, rest)
        elif rest >= 12:                      # list above, detail below
            list_h = max(5, min(rest - 6, rest * 2 // 5))
            self.draw_list(screen, 0, y, width, list_h)
            self.draw_detail(screen, 0, y + list_h, width, rest - list_h)
        elif self.mode == 0:                  # room for one: the briefing when it is chosen
            self.single = True
            self.draw_detail(screen, 0, y, width, rest)
        else:
            self.single = True
            self.draw_list(screen, 0, y, width, rest)

    # -- keys --
    def key(self, name: str) -> bool:
        """Handles one key. Returns False to quit."""
        globe = self.globe
        step = 14 / globe.zoom
        now = time.time()
        if name in ("q", "\x03"):
            return False
        if name == "esc":
            self.only = ""
        elif name in ("left", "right"):
            globe.lon = (globe.lon + (step if name == "right" else -step) + 540) % 360 - 180
            self.target, self.hold_until = None, now + 40
        elif name in ("up", "down", "j", "k") and self.only == "globe" and name in ("up", "down"):
            globe.lat = max(-85.0, min(85.0, globe.lat + (step if name == "up" else -step) * 0.7))
            self.target, self.hold_until = None, now + 40
        elif name in ("down", "j"):
            if self.mode == 0 or self.only == "detail":
                self.detail_scroll += 1
            else:
                self.pick[self.mode] += 1
                self.detail_scroll = 0
        elif name in ("up", "k"):
            if self.mode == 0 or self.only == "detail":
                self.detail_scroll = max(0, self.detail_scroll - 1)
            else:
                self.pick[self.mode] = max(0, self.pick[self.mode] - 1)
                self.detail_scroll = 0
        elif name == "pgdn":
            self.detail_scroll += 8
        elif name == "pgup":
            self.detail_scroll = max(0, self.detail_scroll - 8)
        elif name in ("+", "="):
            globe.zoom = min(8.0, globe.zoom * 1.35)
        elif name in ("-", "_"):
            globe.zoom = max(0.6, globe.zoom / 1.35)
        elif name == "0":
            globe.zoom, self.target = 1.0, (globe.lon, 22.0)
        elif name in ("1", "2", "3"):
            self.mode, self.detail_scroll = int(name) - 1, 0
        elif name == "tab":
            self.mode, self.detail_scroll = (self.mode + 1) % 3, 0
        elif name == "enter":
            self.go()
            if self.single and self.mode != 0:   # a small terminal shows one thing at a time
                self.only = "detail"
        elif name == "g":
            self.only = "" if self.only == "globe" else "globe"
        elif name == "d":
            self.only = "" if self.only == "detail" else "detail"
        elif name == "o":
            link = self.links[self.pick[1]] if self.mode == 1 and self.pick[1] < len(self.links) else ""
            if link.startswith(("http://", "https://")):
                opener = shutil.which("xdg-open") or shutil.which("open")
                if opener:
                    subprocess.Popen([opener, link], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # noqa: S603
        elif name == "l":
            self.lang = LANGS[(LANGS.index(self.lang) + 1) % len(LANGS)]
            self.remember()
        elif name == "v":
            self.voice.on = not self.voice.on
            self.voice.problem = None
            if self.voice.on:
                self.try_voice()
            self.remember()
        elif name == "s":
            self.next_kind()
        elif name == "p":
            self.listen()
        elif name == "a":
            self.show_planes = not self.show_planes
            self.remember()
        elif name == "r":
            self.rotate = not self.rotate
            self.hold_until = 0.0
            self.remember()
        return True

    def go(self) -> None:
        """Turns the globe to the selected story or conflict."""
        data = self.data
        if not data:
            return
        places = data["stories"].get("countries", {})
        place = next((places[c] for c in self.selected_codes() if c in places), None)
        if place:
            self.target = (place["lon"], place["lat"])
            self.hold_until = time.time() + 60

    def animate(self, dt: float) -> bool:
        """Moves the globe towards its target or turns it slowly. Returns True when it moved."""
        globe = self.globe
        if self.target:
            lon, lat = self.target
            lat = max(-70.0, min(70.0, lat))
            d_lon = (lon - globe.lon + 540) % 360 - 180
            d_lat = lat - globe.lat
            if abs(d_lon) < 0.6 and abs(d_lat) < 0.6:
                globe.lon, globe.lat, self.target = lon, lat, None
            else:
                share = min(1.0, dt * 3.2)
                globe.lon = (globe.lon + d_lon * share + 540) % 360 - 180
                globe.lat += d_lat * share
            return True
        if self.rotate and time.time() >= self.hold_until:
            globe.lon = (globe.lon + 3.0 * dt + 540) % 360 - 180
            return True
        return False


KEYS = {b"\x1b[A": "up", b"\x1b[B": "down", b"\x1b[C": "right", b"\x1b[D": "left", b"\x1bOA": "up", b"\x1bOB": "down",
        b"\x1bOC": "right", b"\x1bOD": "left", b"\x1b[5~": "pgup", b"\x1b[6~": "pgdn", b"\r": "enter", b"\n": "enter", b"\t": "tab"}


def read_keys(fd: int) -> list[str]:
    data = os.read(fd, 256)
    keys: list[str] = []
    while data:
        for sequence, name in KEYS.items():
            if data.startswith(sequence):
                keys.append(name)
                data = data[len(sequence):]
                break
        else:
            if data == b"\x1b":
                keys.append("esc")
                data = b""
            elif data[:1] == b"\x1b":
                data = data[1:]  # an escape sequence we do not use: skip to its last byte
                while data and not (64 <= data[0] <= 126 and data[:1] != b"["):
                    data = data[1:]
                data = data[1:]
            else:
                keys.append(data[:1].decode("ascii").lower() if data[0] < 128 else "")
                data = data[1:]
    return keys


def run(app: App, once: tuple[int, int] | None) -> None:
    out = sys.stdout
    if once:
        app.rotate = False
        app.load_once()
        if app.target:
            app.globe.lon, app.globe.lat, app.target = app.target[0], max(-70.0, min(70.0, app.target[1])), None
        screen = Screen(once[0], once[1])
        app.draw(screen, time.time())
        out.write("\n".join(screen.row_text(y) for y in range(screen.height)) + "\n")
        return
    import termios
    import tty

    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    resized = threading.Event()
    signal.signal(signal.SIGWINCH, lambda *_: resized.set())
    threading.Thread(target=app.poll, daemon=True).start()
    out.write("\x1b[?1049h\x1b[?25l\x1b[?7l")
    try:
        tty.setcbreak(fd)
        size = shutil.get_terminal_size()
        screen = Screen(size.columns, size.lines)
        last = time.monotonic()
        drawn_second = -1
        while True:
            if resized.is_set():
                resized.clear()
                size = shutil.get_terminal_size()
                screen = Screen(size.columns, size.lines)
                out.write("\x1b[2J")
                drawn_second = -1
            moving = bool(app.target) or (app.rotate and time.time() >= app.hold_until)
            ready, _, _ = select.select([fd], [], [], 0.12 if moving else 0.25)
            dirty = False
            if ready:
                for name in read_keys(fd):
                    if name and not app.key(name):
                        return
                    dirty = True
            tick = time.monotonic()
            if app.animate(tick - last):
                dirty = True
            last = tick
            if app.fresh.is_set():
                app.fresh.clear()
                dirty = True
            now = time.time()
            if dirty or int(now) != drawn_second:
                drawn_second = int(now)
                with app.lock:
                    app.draw(screen, now)
                if app.bell:
                    app.bell = False
                    out.write("\a")
                screen.flush(out)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        out.write("\x1b[?7h\x1b[?25h\x1b[?1049l")
        out.flush()
        app.link.close()


def show_web(link: Link, lang: str) -> int:
    """`renbode web`: the same way to the server, shown in the browser instead of here."""
    text = TEXT.get(lang, TEXT["en"])
    source = link.source
    if source is None or not source.remote:
        print(f"{text['offline']}  {link.error or text['no_server']}", file=sys.stderr)
        return 1
    address = source.base.replace("127.0.0.1", "localhost")  # the name people type; a browser keeps settings per name
    print(text["web_open"].format(url=address), flush=True)
    opener = shutil.which("xdg-open") or shutil.which("open")
    if opener:
        subprocess.Popen([opener, address], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # noqa: S603
    try:
        while link.tunnel is not None and link.tunnel.poll() is None:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        link.close()
    return 0


# What `renbode sound` prints. English and Korean; other languages read the English.
CHECK_TEXT = {
    "en": {
        "title": "sound check", "server": "server", "voices": "voices", "files": "files", "players": "players", "play": "play",
        "output": "output", "settings": "settings", "result": "RESULT",
        "no_way": "not reached", "none": "none",
        "no_voices": "the server offers no voice for the language {lang}. Server voices are installed on the server with deploy/install-voice.sh; Chinese has none.",
        "no_files": "the server has made no sound file for {lang} yet. A few minutes after the server is updated they are there; try again then.",
        "no_players": "this computer has no program that plays a sound file. Install one, for example:  sudo pacman -S mpv   (Debian, Ubuntu: sudo apt install mpv)",
        "sentence": "test sentence", "alert": "an alert (no test sentence yet)", "missing": "no file yet",
        "got": "received {n} bytes ({kind})", "not_got": "NOT received: {why}", "odd": "not a sound file",
        "ended": "{name}: ended with {code} after {secs:.1f} s", "no_end": "{name}: {why}",
        "early": "the sound is {secs:.1f} s long, so NOTHING was played",
        "muted": "the sound output is MUTED", "zero": "the volume is 0",
        "all_ok": "{n} of {m} voices were played and the player reported no error. If you heard them, sound works: in renbode press v, then s to change the voice. "
                  "If you heard nothing, the cause is this computer's sound output: see the line 'output' (volume, mute, which device).",
        "some_bad": "{n} of {m} voices were played. The lines above say what failed.",
        "voice_on": "voice on", "voice_off": "voice off (the v key switches it on)", "kind": "voice chosen: {kind}", "language": "language {lang}",
    },
    "ko": {
        "title": "소리 점검", "server": "서버", "voices": "목소리", "files": "파일", "players": "재생기", "play": "재생",
        "output": "출력", "settings": "설정", "result": "결과",
        "no_way": "연결하지 못함", "none": "없음",
        "no_voices": "서버가 {lang} 언어의 목소리를 제공하지 않습니다. 서버 목소리는 서버에서 deploy/install-voice.sh 로 설치하며, 중국어는 없습니다.",
        "no_files": "서버가 아직 {lang} 음성 파일을 만들지 않았습니다. 서버를 갱신하고 몇 분 뒤에 생깁니다. 그때 다시 실행하세요.",
        "no_players": "이 컴퓨터에 소리 파일을 재생할 프로그램이 없습니다. 하나 설치하세요. 예:  sudo pacman -S mpv   (Debian, Ubuntu: sudo apt install mpv)",
        "sentence": "시험 문장", "alert": "속보 (시험 문장은 아직 없음)", "missing": "파일이 아직 없음",
        "got": "{n}바이트 받음 ({kind})", "not_got": "받지 못함: {why}", "odd": "소리 파일이 아님",
        "ended": "{name}: {secs:.1f}초 뒤 종료 코드 {code}", "no_end": "{name}: {why}",
        "early": "소리 길이가 {secs:.1f}초이므로 재생하지 않은 것입니다",
        "muted": "소리 출력이 음소거 상태입니다", "zero": "음량이 0입니다",
        "all_ok": "목소리 {m}개 중 {n}개를 재생했고 재생기가 오류를 내지 않았습니다. 들렸다면 소리는 정상입니다: renbode 에서 v 를 누르고, s 로 목소리를 바꾸세요. "
                  "아무것도 들리지 않았다면 원인은 이 컴퓨터의 소리 출력입니다: 위 '출력' 줄(음량, 음소거, 출력 장치)을 보세요.",
        "some_bad": "목소리 {m}개 중 {n}개를 재생했습니다. 무엇이 실패했는지는 위 줄에 있습니다.",
        "voice_on": "음성 켜짐", "voice_off": "음성 꺼짐 (v 키로 켭니다)", "kind": "고른 목소리: {kind}", "language": "언어 {lang}",
    },
}


def sound_kind(data: bytes) -> str:
    """mp3, wav, or an empty text for anything else."""
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav"
    if data[:3] == b"ID3" or (len(data) > 2 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
        return "mp3"
    return ""


def output_state() -> list[str]:
    """What this computer says about its sound output, when it has a program to ask."""
    found = []
    for command in (["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], ["pactl", "get-default-sink"], ["pactl", "get-sink-mute", "@DEFAULT_SINK@"]):
        if not shutil.which(command[0]):
            continue
        try:
            done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=5, check=False)  # noqa: S603
        except (OSError, subprocess.SubprocessError):
            continue
        text = (done.stdout or done.stderr).decode("utf-8", "replace").strip().splitlines()
        if text:
            found.append(f"{' '.join(command[:2])}: {text[0][:120]}")
    return found


def check_sound(link: Link, lang: str, config: dict, out=None) -> int:
    """`renbode sound`: plays every server voice once and says step by step what worked, so that
    "no sound" can be told apart: the server, the way there, the player, or the sound output."""
    out = out or sys.stdout
    say = CHECK_TEXT.get(lang, CHECK_TEXT["en"])
    names = TEXT.get(lang, TEXT["en"])

    def row(label: str, text: str) -> None:
        print(f"{say[label]:<9} {text}", file=out, flush=True)

    print(f"renbode {VERSION} · {say['title']}", file=out, flush=True)
    kind = str(config.get("voice_kind") or "auto")
    row("settings", f"{say['voice_on'] if config.get('voice') else say['voice_off']} · {say['kind'].format(kind=kind)} · {say['language'].format(lang=lang)}")
    source = link.source
    try:
        if source is None:
            row("server", f"{say['no_way']}: {hide(link.error or names['no_server'], link.servers)}")
            return 1
        row("server", "SSH" if link.tunnel is not None else ("URL" if link.fixed else "localhost"))
        try:
            doc = source.json("data/alerts.json")
        except (OSError, ValueError, urllib.error.URLError) as exc:
            row("voices", f"{say['no_way']}: alerts.json: {type(exc).__name__}")
            return 1
        voices = [v for v in (doc.get("voices") or []) if isinstance(v, dict) and isinstance(v.get("id"), str)] if isinstance(doc, dict) else []
        row("voices", ", ".join(f"{v['id']}({','.join(v.get('languages') or [])})" for v in voices) or say["none"])
        offered = [v for v in voices if lang in (v.get("languages") or [])]
        if not offered:
            row("result", say["no_voices"].format(lang=lang))
            return 1
        alerts = [a for a in doc.get("alerts", []) if isinstance(a, dict)]
        chosen: list[tuple[str, str, str]] = []   # voice, path, what it is
        listed = []
        for voice in offered:
            path = (voice.get("test") or {}).get(lang)
            what = say["sentence"]
            if not (isinstance(path, str) and SOUND_PATH.match(path)):
                path = next((p for p in (((a.get("audio") or {}).get(voice["id"]) or {}).get(lang) for a in alerts)
                             if isinstance(p, str) and SOUND_PATH.match(p)), None)
                what = say["alert"]
            if path:
                chosen.append((voice["id"], path, what))
                listed.append(f"{voice['id']}: {what}")
            else:
                listed.append(f"{voice['id']}: {say['missing']}")
        spoken = sum(1 for a in alerts if a.get("audio"))
        row("files", "; ".join(listed) + f"; alerts {spoken}/{len(alerts)}")
        if not chosen:
            row("result", say["no_files"].format(lang=lang))
            return 1
        players = found_players()
        row("players", ", ".join(name for name, _, _ in players) or say["none"])
        if not players:
            row("result", say["no_players"])
            return 1
        played = 0
        for voice, path, _ in chosen:
            label = names.get(f"kind_{voice}", voice)
            try:
                data = source.read(f"data/{path}", timeout=20)
            except (OSError, ValueError, urllib.error.URLError) as exc:
                row("play", f"{voice} ({label}): {say['not_got'].format(why=type(exc).__name__)}")
                continue
            kind_found = sound_kind(data)
            if len(data) < 500 or not kind_found:
                row("play", f"{voice} ({label}): {say['got'].format(n=len(data), kind=say['odd'])}")
                continue
            row("play", f"{voice} ({label}): {say['got'].format(n=len(data), kind=kind_found)} …")
            length = sound_seconds(data)
            tried = play_bytes(players, data, path.rsplit(".", 1)[-1], timeout=60)
            for name, code, said, seconds, good in tried:
                text = say["ended"].format(name=name, code=code, secs=seconds) if code is not None else say["no_end"].format(name=name or "?", why=said)
                if said == EARLY:
                    text += " — " + say["early"].format(secs=length or 0)
                elif said and not good and code is not None:
                    text += f" — {said}"
                row("play", f"   {text}")
            if tried and tried[-1][4]:
                played += 1
        state = output_state()
        warn = []
        if any("MUTED" in line or "Mute: yes" in line for line in state):
            warn.append(say["muted"])
        if any(re.search(r"Volume: 0\.00\b", line) for line in state):
            warn.append(say["zero"])
        row("output", "; ".join(state + warn) or "–")
        row("result", (say["all_ok"] if played == len(chosen) else say["some_bad"]).format(n=played, m=len(chosen)))
        return 0 if played else 1
    finally:
        link.close()


def main() -> int:
    parser = argparse.ArgumentParser(prog="renbode", description="Renbode in a terminal")
    parser.add_argument("what", nargs="?", choices=("web", "sound"),
                        help="web: open the web page in the browser instead of the terminal view; "
                             "sound: play every server voice once and say what worked")
    parser.add_argument("--server", metavar="USER@ADDRESS", action="append",
                        help="the SSH address of the Renbode server; give it more than once for several, tried in order "
                             "(remembered; replaces the addresses remembered before)")
    parser.add_argument("--url", default=os.environ.get("RENBODE_URL"),
                        help="read from this address (or a folder that holds data/) instead of finding the server")
    parser.add_argument("--lang", choices=LANGS, help="language (remembered; default: from the system, else English)")
    parser.add_argument("--voice", action="store_true", help="read breaking reports aloud (remembered; the v key switches it)")
    parser.add_argument("--show-server", action="store_true", help="show the server's address on the screen (hidden otherwise)")
    parser.add_argument("--once", metavar="COLSxROWS", help="draw one frame of that size to standard output and exit")
    parser.add_argument("--colors", help=argparse.SUPPRESS)  # accepted for old command lines; there are no colours any more
    parser.add_argument("--version", action="version", version=f"renbode {VERSION}")
    args = parser.parse_args()
    config = load_config()
    servers = [name for name in config.get("servers", []) if isinstance(name, str)]
    if args.server:
        # The addresses given are the whole list from now on, tried in this order: an address that
        # no longer works (a renamed account, an old network) is gone without editing a file.
        for name in args.server:
            if not SERVER_NAME.match(name):
                print(f"renbode: not an SSH address: {name}", file=sys.stderr)
                return 2
        servers = list(dict.fromkeys(args.server))
        config["servers"] = servers
        save_config(config)
    system = (os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or "en")[:2].lower()
    lang = args.lang or config.get("lang") or system
    if lang not in LANGS:
        lang = "en"
    once = None
    if args.once:
        cols, rows = args.once.lower().split("x")
        once = (int(cols), int(rows))
    elif args.what != "sound" and not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("renbode: needs a terminal (or --once COLSxROWS)", file=sys.stderr)
        return 2
    link = Link(args.url, servers)
    if not once and not args.url and not servers and not Source(f"http://127.0.0.1:{SERVER_PORT}").answers():
        # First start: ask once where the server is.
        try:
            answer = input(TEXT.get(lang, TEXT["en"])["ask_server"]).strip()
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer and SERVER_NAME.match(answer):
            config["servers"] = link.servers = [answer]
            save_config(config)
    if not once and not link.fixed and not link.connect() and link.servers and \
            any(word in link.error for word in ("Permission denied", "Host key verification failed")):
        # The quiet attempt was refused because the server wants an answer from a person.
        print(TEXT.get(lang, TEXT["en"])["ssh_asks"], flush=True)
        try:
            link.connect(ask=True)
        except KeyboardInterrupt:
            link.close()
            return 130
    if args.what == "web":
        return show_web(link, lang)
    if args.what == "sound":
        return check_sound(link, lang, config)
    app = App(link, config, lang, bool(args.voice or config.get("voice")))
    app.show_server = app.show_server or args.show_server
    if args.lang or args.voice:
        app.remember()
    try:
        run(app, once)
    except KeyboardInterrupt:
        pass
    finally:
        app.voice.stop()   # a reading does not go on after the program has ended
        link.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
