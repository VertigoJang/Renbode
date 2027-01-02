#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Renbode in a terminal: a line-drawn globe, breaking reports, the briefing, reports and conflicts.

Type `renbode`. It runs on this computer and reaches the Renbode server by itself: when nothing
answers on this computer it opens an SSH tunnel to the server it was told about once
(`renbode --server user@address`, kept in ~/.config/renbode/tui.json) and closes it on exit.

Black and white only: it uses the terminal's own two colours with bold, dim and reversed text.
The globe is drawn with lines: as a picture with smooth lines where the terminal can show pictures
(the Kitty graphics protocol: Ghostty, Kitty and others), else with line characters; `--globe dots`
gives the earlier Braille dots. The layout follows the size of the terminal.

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

VERSION = "0.14.0"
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
        "signs": "Warnings", "markets": "Markets", "flag_ordered": "Staff ordered to leave", "flag_authorized": "Staff allowed to leave", "flag_leave": "Citizens told to leave now", "flag_closed": "Embassy closed", "partial": "parts", "signs_note": "A government pulling out its people is a strong warning, not a forecast of war.", "markets_note": "Daily values, not live prices. The date beside each figure is the day it is from; the change is against the value before it.", "g_indices": "Share indices", "g_volatility": "Volatility", "g_energy": "Commodities", "g_rates": "Interest and dollar", "g_fx": "Exchange rates",
        "search": "Search reports",
        "intensity": "Intensity", "lvl1": "Watch", "lvl2": "Tense", "lvl3": "Escalating", "lvl4": "Severe", "ipReports": "reports", "ipOutlets": "outlets", "ipUrgent": "urgent", "ipViolent": "fighting named", "intensityInfo": "Intensity is worked out by fixed rules from the reports of the last two days: how many there are, how many outlets carry them, how many were judged urgent and how many headlines name fighting or deaths. It measures reporting, not casualties, and it is not a forecast. On the map: cyan is level 1, amber 2, red 3, red with hatching 4.",
        "welcome": "Welcome to Renbode. Reports on conflicts around the world, as they come in.",
        "notice": "Notice", "sumReports": "{n} reports, {u} of them urgent.", "sumConflicts": "{n} conflicts listed.", "sumConflictsTop": "Most intense: {name}, {word}.", "sumSigns": "{n} countries with warnings, {e} recent changes.",
        "briefing": "Briefing", "unverified": "Unverified", "reports": "Reports", "conflicts": "Conflicts", "breaking": "Breaking", "events": "Events",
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
        "help": "Tab 1-5 view  ↑↓ move  PgUp PgDn scroll  Enter go  ←→ turn  +/- zoom  g globe  l language  v voice  s speaker  a aircraft  r rotate  o open  q quit",
    },
    "ko": {
        "signs": "징후", "markets": "시장", "flag_ordered": "인원 철수 명령", "flag_authorized": "인원 자진 출국 허가", "flag_leave": "자국민 즉시 출국 권고", "flag_closed": "대사관 폐쇄", "partial": "일부 지역", "signs_note": "정부가 자국 인원을 빼는 것은 강한 경고이지, 전쟁 예고는 아닙니다.", "markets_note": "하루 단위 값이며 실시간 시세가 아닙니다. 각 값 옆의 날짜가 기준일이고, 변동률은 바로 앞 값과 비교한 것입니다.", "g_indices": "주가지수", "g_volatility": "변동성", "g_energy": "원자재", "g_rates": "금리·달러", "g_fx": "환율",
        "search": "보도 검색",
        "intensity": "강도", "lvl1": "관찰", "lvl2": "긴장", "lvl3": "격화", "lvl4": "극심", "ipReports": "보도", "ipOutlets": "언론사", "ipUrgent": "긴급", "ipViolent": "교전 언급", "intensityInfo": "강도는 최근 이틀의 보도를 정해진 규칙으로 계산한 값입니다. 보도 수, 보도한 언론사 수, 긴급으로 판정된 기사 수, 제목에 교전·사망이 언급된 기사 수를 더합니다. 보도의 양을 잰 것이지 사상자 수가 아니며 예측도 아닙니다. 지도에서는 1단계 청록, 2단계 주황, 3단계 빨강, 4단계 빨강에 빗금으로 표시합니다.",
        "welcome": "렌보더에 오신 것을 환영합니다. 세계 분쟁 소식을 들어오는 대로 전해 드립니다.",
        "notice": "안내", "sumReports": "보도 {n}건, 그중 긴급 {u}건.", "sumConflicts": "분쟁 {n}건.", "sumConflictsTop": "가장 격한 곳은 {name}, {word} 단계.", "sumSigns": "경보가 있는 나라 {n}곳, 최근 변화 {e}건.",
        "briefing": "브리핑", "unverified": "미확인", "reports": "보도", "conflicts": "분쟁", "breaking": "속보", "events": "사건",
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
        "help": "Tab 1-5 화면  ↑↓ 이동  PgUp PgDn 넘기기  Enter 이동  ←→ 돌리기  +/- 확대  g 지구본  l 언어  v 음성  s 목소리  a 군용기  r 회전  o 열기  q 종료",
    },
    "de": {
        "signs": "Warnungen", "markets": "Märkte", "flag_ordered": "Personal abgezogen", "flag_authorized": "Ausreise des Personals erlaubt", "flag_leave": "Bürger sollen sofort ausreisen", "flag_closed": "Botschaft geschlossen", "partial": "Teile", "signs_note": "Zieht eine Regierung ihre Leute ab, ist das eine starke Warnung, keine Vorhersage eines Krieges.", "markets_note": "Tageswerte, keine Echtzeitkurse. Das Datum neben jedem Wert ist sein Stichtag; die Veränderung bezieht sich auf den Wert davor.", "g_indices": "Aktienindizes", "g_volatility": "Volatilität", "g_energy": "Rohstoffe", "g_rates": "Zinsen und Dollar", "g_fx": "Wechselkurse",
        "search": "Meldungen suchen",
        "intensity": "Intensität", "lvl1": "Beobachtung", "lvl2": "Angespannt", "lvl3": "Eskalierend", "lvl4": "Schwer", "ipReports": "Berichte", "ipOutlets": "Medien", "ipUrgent": "dringend", "ipViolent": "Kämpfe genannt", "intensityInfo": "Die Intensität wird nach festen Regeln aus den Berichten der letzten zwei Tage berechnet: Zahl der Berichte, Zahl der Medien, als dringend eingestufte Meldungen und Schlagzeilen, die Kämpfe oder Tote nennen. Sie misst die Berichterstattung, nicht die Opferzahl, und ist keine Prognose. Auf der Karte: Cyan Stufe 1, Orange 2, Rot 3, Rot mit Schraffur 4.",
        "welcome": "Willkommen bei Renbode. Meldungen zu Konflikten weltweit, sobald sie eintreffen.",
        "notice": "Hinweis", "sumReports": "{n} Meldungen, davon {u} dringend.", "sumConflicts": "{n} Konflikte gelistet.", "sumConflictsTop": "Am heftigsten: {name}, {word}.", "sumSigns": "{n} Länder mit Warnungen, {e} neue Änderungen.",
        "briefing": "Briefing", "unverified": "Unbestätigt", "reports": "Meldungen", "conflicts": "Konflikte", "breaking": "Eilmeldung", "events": "Ereignisse",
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
        "help": "Tab 1-5 Ansicht  ↑↓ bewegen  Bild↑↓ blättern  Enter hin  ←→ drehen  +/- Zoom  g Globus  l Sprache  v Stimme  s Sprecher  a Flugzeuge  r Drehung  o öffnen  q Ende",
    },
    "ja": {
        "signs": "兆候", "markets": "市場", "flag_ordered": "職員に退避命令", "flag_authorized": "職員の自主退避を許可", "flag_leave": "自国民に即時出国を勧告", "flag_closed": "大使館閉鎖", "partial": "一部地域", "signs_note": "政府が自国の職員を退避させるのは強い警告であり、戦争の予告ではありません。", "markets_note": "日次の値であり、リアルタイムの相場ではありません。各値の横の日付が基準日で、変化率は直前の値との比較です。", "g_indices": "株価指数", "g_volatility": "ボラティリティ", "g_energy": "商品", "g_rates": "金利・ドル", "g_fx": "為替レート",
        "search": "報道を検索",
        "intensity": "強度", "lvl1": "注視", "lvl2": "緊張", "lvl3": "激化", "lvl4": "深刻", "ipReports": "報道", "ipOutlets": "媒体", "ipUrgent": "緊急", "ipViolent": "戦闘の言及", "intensityInfo": "強度は直近2日間の報道から決まった規則で計算した値です。報道の数、報じた媒体の数、緊急と判定された記事の数、見出しに戦闘や死者が出てくる記事の数を合計します。報道の量を測ったもので、死傷者数でも予測でもありません。地図では1がシアン、2がオレンジ、3が赤、4が赤に斜線です。",
        "welcome": "Renbodeへようこそ。世界の紛争に関する報道を、届きしだいお伝えします。",
        "notice": "お知らせ", "sumReports": "報道{n}件、うち緊急{u}件。", "sumConflicts": "紛争{n}件。", "sumConflictsTop": "最も激しいのは{name}、{word}。", "sumSigns": "警告のある国{n}か国、最近の変化{e}件。",
        "briefing": "ブリーフィング", "unverified": "未確認", "reports": "報道", "conflicts": "紛争", "breaking": "速報", "events": "事案",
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
        "help": "Tab 1-5 画面  ↑↓ 移動  PgUp PgDn 送り  Enter 移動  ←→ 回す  +/- 拡大  g 地球儀  l 言語  v 音声  s 話者  a 軍用機  r 回転  o 開く  q 終了",
    },
    "fr": {
        "signs": "Alertes", "markets": "Marchés", "flag_ordered": "Départ du personnel ordonné", "flag_authorized": "Départ du personnel autorisé", "flag_leave": "Citoyens appelés à partir immédiatement", "flag_closed": "Ambassade fermée", "partial": "certaines zones", "signs_note": "Un gouvernement qui retire son personnel donne un avertissement fort, pas une prévision de guerre.", "markets_note": "Valeurs quotidiennes, pas des cours en direct. La date à côté de chaque valeur est son jour de référence ; la variation est calculée par rapport à la valeur précédente.", "g_indices": "Indices boursiers", "g_volatility": "Volatilité", "g_energy": "Matières premières", "g_rates": "Taux et dollar", "g_fx": "Taux de change",
        "search": "Rechercher dans les articles",
        "intensity": "Intensité", "lvl1": "Veille", "lvl2": "Tendu", "lvl3": "Escalade", "lvl4": "Grave", "ipReports": "articles", "ipOutlets": "médias", "ipUrgent": "urgents", "ipViolent": "combats cités", "intensityInfo": "L’intensité est calculée selon des règles fixes à partir des articles des deux derniers jours : leur nombre, le nombre de médias, les sujets jugés urgents et les titres qui mentionnent des combats ou des morts. Elle mesure la couverture, pas le nombre de victimes, et ce n’est pas une prévision. Sur la carte : cyan niveau 1, orange 2, rouge 3, rouge hachuré 4.",
        "welcome": "Bienvenue sur Renbode. Les informations sur les conflits dans le monde, dès qu’elles arrivent.",
        "notice": "Avis", "sumReports": "{n} articles, dont {u} urgents.", "sumConflicts": "{n} conflits répertoriés.", "sumConflictsTop": "Le plus intense : {name}, {word}.", "sumSigns": "{n} pays avec avertissements, {e} changements récents.",
        "briefing": "Briefing", "unverified": "Non confirmé", "reports": "Dépêches", "conflicts": "Conflits", "breaking": "Dernière minute", "events": "Événements",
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
        "help": "Tab 1-5 vue  ↑↓ bouger  PgUp PgDn défiler  Entrée aller  ←→ tourner  +/- zoom  g globe  l langue  v voix  s locuteur  a aéronefs  r rotation  o ouvrir  q quitter",
    },
    "zh": {
        "signs": "征兆", "markets": "市场", "flag_ordered": "下令撤离人员", "flag_authorized": "允许人员自愿撤离", "flag_leave": "要求公民立即离境", "flag_closed": "使馆关闭", "partial": "部分地区", "signs_note": "政府撤走本国人员是强烈的警告，并不是对战争的预告。", "markets_note": "这是每日数值，不是实时行情。每个数值旁的日期是其基准日，涨跌幅是与前一个数值相比。", "g_indices": "股指", "g_volatility": "波动率", "g_energy": "大宗商品", "g_rates": "利率与美元", "g_fx": "汇率",
        "search": "搜索报道",
        "intensity": "强度", "lvl1": "关注", "lvl2": "紧张", "lvl3": "升级", "lvl4": "严重", "ipReports": "报道", "ipOutlets": "媒体", "ipUrgent": "紧急", "ipViolent": "提及交战", "intensityInfo": "强度是按固定规则根据最近两天的报道计算的：报道数量、报道的媒体数量、被判定为紧急的新闻数量，以及标题提到交战或死亡的新闻数量。它衡量的是报道量，不是伤亡人数，也不是预测。地图上：青色为1级，橙色为2级，红色为3级，红色加斜线为4级。",
        "welcome": "欢迎使用 Renbode。世界各地的冲突报道，一有消息即为您播报。",
        "notice": "通知", "sumReports": "报道{n}条，其中紧急{u}条。", "sumConflicts": "冲突{n}个。", "sumConflictsTop": "最激烈的是{name}，{word}。", "sumSigns": "有警告的国家{n}个，近期变化{e}项。",
        "briefing": "简报", "unverified": "未证实", "reports": "报道", "conflicts": "冲突", "breaking": "突发", "events": "事件",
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
        "help": "Tab 1-5 画面  ↑↓ 移动  PgUp PgDn 翻页  Enter 前往  ←→ 转动  +/- 缩放  g 地球  l 语言  v 语音  s 发音人  a 军机  r 旋转  o 打开  q 退出",
    },
    "ru": {
        "signs": "Признаки", "markets": "Рынки", "flag_ordered": "Персоналу приказано уехать", "flag_authorized": "Персоналу разрешено уехать", "flag_leave": "Гражданам советуют уехать немедленно", "flag_closed": "Посольство закрыто", "partial": "часть страны", "signs_note": "Когда правительство вывозит своих людей, это серьёзное предупреждение, а не прогноз войны.", "markets_note": "Это дневные значения, а не котировки в реальном времени. Дата рядом с каждым значением — день, к которому оно относится; изменение считается к предыдущему значению.", "g_indices": "Фондовые индексы", "g_volatility": "Волатильность", "g_energy": "Сырьё", "g_rates": "Ставки и доллар", "g_fx": "Курсы валют",
        "search": "Поиск по сообщениям",
        "intensity": "Интенсивность", "lvl1": "Наблюдение", "lvl2": "Напряжённость", "lvl3": "Эскалация", "lvl4": "Тяжёлая", "ipReports": "сообщения", "ipOutlets": "СМИ", "ipUrgent": "срочные", "ipViolent": "упомянуты бои", "intensityInfo": "Интенсивность рассчитывается по фиксированным правилам на основе сообщений за последние два дня: их число, число СМИ, число сообщений, признанных срочными, и число заголовков, где упомянуты бои или погибшие. Это мера освещения в СМИ, а не числа жертв, и не прогноз. На карте: бирюзовый — уровень 1, оранжевый — 2, красный — 3, красный со штриховкой — 4.",
        "welcome": "Добро пожаловать в Renbode. Сообщения о конфликтах по всему миру — по мере поступления.",
        "notice": "Уведомление", "sumReports": "Сообщений: {n}, из них срочных: {u}.", "sumConflicts": "Конфликтов в списке: {n}.", "sumConflictsTop": "Самый интенсивный: {name}, {word}.", "sumSigns": "Стран с предупреждениями: {n}, недавних изменений: {e}.",
        "briefing": "Сводка", "unverified": "Не подтверждено", "reports": "Сообщения", "conflicts": "Конфликты", "breaking": "Срочно", "events": "События",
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
        "help": "Tab 1-5 вид  ↑↓ движение  PgUp PgDn листать  Enter перейти  ←→ повернуть  +/- масштаб  g шар  l язык  v голос  s диктор  a авиация  r вращение  o открыть  q выход",
    },
    "es": {
        "signs": "Señales", "markets": "Mercados", "flag_ordered": "Salida del personal ordenada", "flag_authorized": "Salida del personal autorizada", "flag_leave": "Piden a sus ciudadanos salir ya", "flag_closed": "Embajada cerrada", "partial": "algunas zonas", "signs_note": "Que un gobierno retire a su gente es una advertencia fuerte, no un pronóstico de guerra.", "markets_note": "Valores diarios, no precios en tiempo real. La fecha junto a cada cifra es su día de referencia; la variación es respecto al valor anterior.", "g_indices": "Índices bursátiles", "g_volatility": "Volatilidad", "g_energy": "Materias primas", "g_rates": "Tipos y dólar", "g_fx": "Tipos de cambio",
        "search": "Buscar noticias",
        "intensity": "Intensidad", "lvl1": "Vigilancia", "lvl2": "Tensión", "lvl3": "Escalada", "lvl4": "Grave", "ipReports": "noticias", "ipOutlets": "medios", "ipUrgent": "urgentes", "ipViolent": "combates citados", "intensityInfo": "La intensidad se calcula con reglas fijas a partir de las noticias de los dos últimos días: cuántas hay, cuántos medios las publican, cuántas se juzgaron urgentes y cuántos titulares mencionan combates o muertes. Mide la cobertura, no las víctimas, y no es una previsión. En el mapa: cian nivel 1, naranja 2, rojo 3, rojo rayado 4.",
        "welcome": "Bienvenido a Renbode. Noticias sobre conflictos en todo el mundo, en cuanto llegan.",
        "notice": "Aviso", "sumReports": "{n} noticias, {u} urgentes.", "sumConflicts": "{n} conflictos en la lista.", "sumConflictsTop": "El más intenso: {name}, {word}.", "sumSigns": "{n} países con advertencias, {e} cambios recientes.",
        "briefing": "Resumen", "unverified": "Sin confirmar", "reports": "Informes", "conflicts": "Conflictos", "breaking": "Última hora", "events": "Sucesos",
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
        "help": "Tab 1-5 vista  ↑↓ mover  PgUp PgDn pasar  Enter ir  ←→ girar  +/- zoom  g globo  l idioma  v voz  s locutor  a aeronaves  r rotación  o abrir  q salir",
    },
    "pt": {
        "signs": "Sinais", "markets": "Mercados", "flag_ordered": "Saída do pessoal ordenada", "flag_authorized": "Saída do pessoal autorizada", "flag_leave": "Cidadãos orientados a sair já", "flag_closed": "Embaixada fechada", "partial": "algumas áreas", "signs_note": "Um governo retirar o seu pessoal é um alerta forte, não uma previsão de guerra.", "markets_note": "Valores diários, não cotações em tempo real. A data ao lado de cada número é o dia de referência; a variação é em relação ao valor anterior.", "g_indices": "Índices de ações", "g_volatility": "Volatilidade", "g_energy": "Matérias-primas", "g_rates": "Juros e dólar", "g_fx": "Câmbio",
        "search": "Buscar notícias",
        "intensity": "Intensidade", "lvl1": "Vigilância", "lvl2": "Tensão", "lvl3": "Escalada", "lvl4": "Grave", "ipReports": "notícias", "ipOutlets": "veículos", "ipUrgent": "urgentes", "ipViolent": "combates citados", "intensityInfo": "A intensidade é calculada por regras fixas a partir das notícias dos últimos dois dias: quantas são, quantos veículos as publicam, quantas foram julgadas urgentes e quantos títulos mencionam combates ou mortes. Mede a cobertura, não as vítimas, e não é uma previsão. No mapa: ciano nível 1, laranja 2, vermelho 3, vermelho hachurado 4.",
        "welcome": "Bem-vindo ao Renbode. Notícias sobre conflitos em todo o mundo, assim que chegam.",
        "notice": "Aviso", "sumReports": "{n} notícias, {u} urgentes.", "sumConflicts": "{n} conflitos na lista.", "sumConflictsTop": "O mais intenso: {name}, {word}.", "sumSigns": "{n} países com alertas, {e} mudanças recentes.",
        "briefing": "Resumo", "unverified": "Não confirmado", "reports": "Relatos", "conflicts": "Conflitos", "breaking": "Urgente", "events": "Eventos",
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
        "help": "Tab 1-5 tela  ↑↓ mover  PgUp PgDn rolar  Enter ir  ←→ girar  +/- zoom  g globo  l idioma  v voz  s locutor  a aeronaves  r rotação  o abrir  q sair",
    },
    "ar": {
        "signs": "مؤشرات", "markets": "الأسواق", "flag_ordered": "أمر بمغادرة الموظفين", "flag_authorized": "السماح بمغادرة الموظفين", "flag_leave": "دعوة المواطنين إلى المغادرة فورًا", "flag_closed": "السفارة مغلقة", "partial": "بعض المناطق", "signs_note": "سحب حكومةٍ لموظفيها تحذير قوي، وليس توقعًا بالحرب.", "markets_note": "قيم يومية وليست أسعارًا لحظية. التاريخ بجانب كل قيمة هو يومها المرجعي، والتغيّر محسوب مقارنةً بالقيمة السابقة.", "g_indices": "مؤشرات الأسهم", "g_volatility": "التقلب", "g_energy": "السلع", "g_rates": "الفائدة والدولار", "g_fx": "أسعار الصرف",
        "search": "ابحث في التقارير",
        "intensity": "الشدة", "lvl1": "مراقبة", "lvl2": "توتر", "lvl3": "تصعيد", "lvl4": "شديد", "ipReports": "تقارير", "ipOutlets": "وسائل إعلام", "ipUrgent": "عاجلة", "ipViolent": "ذكر قتال", "intensityInfo": "تُحسب الشدة بقواعد ثابتة من تقارير اليومين الأخيرين: عددها، وعدد وسائل الإعلام التي نشرتها، وعدد الأخبار التي عُدّت عاجلة، وعدد العناوين التي تذكر قتالًا أو قتلى. هي مقياس لحجم التغطية لا لعدد الضحايا، وليست توقعًا. على الخريطة: السماوي للمستوى 1، والبرتقالي للمستوى 2، والأحمر للمستوى 3، والأحمر المخطط للمستوى 4.",
        "welcome": "مرحبًا بك في Renbode. أخبار النزاعات حول العالم فور ورودها.",
        "notice": "تنبيه", "sumReports": "{n} تقريرًا، منها {u} عاجلة.", "sumConflicts": "{n} نزاعًا في القائمة.", "sumConflictsTop": "الأشد: {name}، {word}.", "sumSigns": "{n} دولة عليها تحذيرات، و{e} تغييرات حديثة.",
        "briefing": "الموجز", "unverified": "غير مؤكد", "reports": "التقارير", "conflicts": "النزاعات", "breaking": "عاجل", "events": "الأحداث",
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
        "help": "Tab 1-5 view  ↑↓ move  PgUp PgDn scroll  Enter go  ←→ turn  +/- zoom  g globe  l language  v voice  s القارئ  a aircraft  r rotate  o open  q quit",
    },
}

RAD = math.pi / 180
ARROWS = "↑↗→↘↓↙←↖"
PRIORITY_MARK = {"high": "●", "medium": "◐", "low": "○"}

# Coasts and borders of the world (Natural Earth 1:110m), packed by web/scripts/make-terminal-lines.mjs.
COAST = (
    "c-kzScU)I>`~ROH3L*}0%MzTp_ntXQbERcvd)eM~xA$G$?Y(zdwyexDx4HKgHzFvC8vzFhJb#??`~LNL$U_dFbKdXwb-mVgqWEL>?2`IarO1t*"
    "v(#$T8Gc{MB9B^R3%XFBRI1XKRHEseeM_T}bl?@V!sEW?D(4u<5fiDw_I>vyy<>N((wt62lgDX)WtG**^8>5!fswpxp$Du+3}5dX+^7}FWKdya"
    "j=9q{ZnZiGO(BYCVz_tr$mCV-^j>3l*(P+SJ#Ul9<z(4{eMWP|?u$~kSng1x$up7F=x~l(>}jjheb=&-N60eIJ>KO}f43o-w&a`{JV%**DK&|A"
    "vT7$^Yfa8pG$qTP6x*54ZAWM0c->T5kiiB@y_bD1116H~VR!i;M;u7LFH`2bob@Xju$CCUrNlegZ9}%X$b;VL5uY`VoQhL+wZdp#-THFM8=P{l"
    "xej-~ciEJ2H03>FiRQ<xD^s55m@j$UNkSyGm`n;iIByyk9f_;A#zoHeM=v0qAsjW!EU)B%9cau=<e1|>4kw<PtTC0vZu3XCSmpxj(tz<C2=DAC"
    "mm0-|bmVIr@xG-FunMP4VF1m@G?7c`&#ipL0D5yd>2#pX<K|h9e%bdnzMH*1$UdvH$q~eG5!p_4pEuixmA2;#*Z6>I&9X0#dB)4>LL6gg#?@TJ"
    "ITP4wH)_*|gN~qY&XA<*XiXODe3ebsWUF&%$Zh=VDRy`{JG_qXyvR)+W1(Mh#J8E^7nGRe9LM>(FWQ!yyq;$)vd9(Q&T{|9W;4ihFkiUWSw3$P"
    "RUOA0{N!ycwGLUHs%T9c`|y&TX+{!v+Le3kOeFiwt|;(V(;3W2<`KzyYLaa;(&@tU+`s|bv&(dDwG-V<XAn*J&;k5tHKv=+8gm_Kksnkvq@BrJ"
    "Yi*|4jN9nI1453I8O4>{N(PY;P58%u9m^uG<`T-u;8#BJlnY!=GBs$h`*hMq%3VmlcRJPodCU*|+c%A3u~!g57rN1gn+eWi<i>f)KQoeb4CYhx"
    "6>3xH3}=|-cb<2+nO^THAGHBB$XJ_H|9WD`^-VA54|fPl?Z9q3u+CIY*p6y6r6WbwV9mDDl%*6}J7SNc*kmiVd5tx=%BG|l#SNtJvW+OQC3RS|"
    "p(tU!g<fq3a%{#_n{mP<KCv#l>_H3-xt${ps5}+da@sWZ+J#Nt%r-MvWjrr!te^ZAN0sy5z<%!{)8{>84d?h@=LlOZso3Zm+tJwWw51Kh7{TRS"
    "z?b%Cd_)}@kem5U@|D!#cFK%rgG=4$w2D(kndxnoTVxs=X-B_`VjnVr|8XPNkwoK&z5dBEf8(6@dp%dvoLf0<IvZ_8mhHKD+v`d9vE6}uWh%3s"
    "$_D>tlc(M4)t+?_yWHz;FSZVsn#k*xI@G;Z@swjc>nc0)sEJJVv@bfA3#h?om1p=3&igzG474F_Jm&*Ovep*l)0)Xvcu9CpFJ>66iHqpRWRAPu"
    "O=gqAYpnNvx^flSj^|6ekil$k<qB$ZGX>UW>5f~I-gPklp%agC)IX_76ZZR^8~un(PxymZyVI|&&Rkm(?Pwxt%36x8#?{;YO?rtaMsdU+UEs|Q"
    "C!Jc<<fWbGl1H)GDAu~!nO@}?Kd=sw^x<mHS>hP(qTG*2=XFYrp(gctX4jLc!$@T^(QLILhpEc5toBEaI)&qoWr2^f&qvJlBL8-bB?eXcgUWgy"
    "L375E$Vl}a(^zB&hSQG0^xjjE`T+?%OcYD0!+W&gNzQv02OLEY{!1NZP=hWJQFIUXUPL@QD0L^L)`&Rgc8dImJj={8&P;20%<qE^Km_$%;x!)d"
    "GJms+C;iuBZmKx#s}wue6HZ`*-<ahs9&nR8eaKvEaoAsoB9eShS1k2>MIyT@PI;$s3^C}#otRBSHh2;JiKa$GrjI&^Ypu&Av|>7qNTL}JhG(uT"
    "@eyT?<+PvEoK)lZwxZOrrZdgfyk;^-Y({my%)O$?LihW&=RIU++R}@wsl^x$7(u4R7FvVJyILgnXP1l3@-b8R-P1l|d#)gr;k4xr4%m+qrf}RC"
    ")*gJKZgA}vIOJruS%njBw8E!N<vTl49S>fg&@8-@BCiRmr`z3Qsn6MlL#ES`RN@)6WJh!YXRSk#jmfgYQg?dPeHM7i0uNb>DkM>0bE;B<c;YFs"
    "F4e+*Sz#+qTAlbMNik<FcCRI#v_7Ye!OCtMOAO68Ya#_!W$EJKG3B0iwN;2Aj?R=>onecgjHynE$z)q<sU=2|Wfh8TNSRSIp%&5nyXd!=2=XoV"
    "jM*kol^E&}OGARLUb5iBhGRKvEW2D{LD+4Vn#hgBQ=Jw|zi%*v65EjDPj2!Hce&QaoU$WV(VXtoCXS=?jx_4eaR(C1B^>l7iah6O|MIARS)X0j"
    "<wr}+w>s5mK`p-S`))-`_8G@obIkL&eK~9^Hk-x@+c3)%l4wK^4w%jn+mLT-w%LFteP@-gGT(LPyGHoUWLB6&45>__(4It7n@$AJK9)81COX`A"
    "y=ca1`_hj{>QP{YE8Xi7*LuzZ4_JeT`W-1x;jo=qWJmUfi0^=B46xT$2XWL<)FhS~<T`|UJ<BS7W3IDU;V{<Oi*?p!nNwL}Bi1;@(>7qflUV2="
    "KCll_l)2T>oHW<t-oZ9cyWa(tc*rLFYz;oMHZvT=3VX8F%X!Ln{OW#}m~9;Y_@`N}G@g%*Vyff$%z7O1fX`WOTP|TBNgVWUHhL)oyp-Rp&h1{!"
    "emA<)vmUWI+K#{M%w06+LMl9GB6kZr?aL3=Wt*LOnMQOajj!2m9d?_<wIS-5z#TkDf36JiWR@e@<DDEgn!CG=EkEPMB+#7tq|=aGVUuf}XLVlb"
    "l3#HT`)$q)e>H<?R%eAJ&NYgL^yEpRsK#5JU#ysG0>^F3EmWm3+3qsinv`_jNi?hN$62eh-BN#Yow1y9i5aZ%fW_``VCCO@mU@gMjpnqcYNsoB"
    "kSK2ABH}sXAAaFq9{20Y?mfx#{%E0v{^gZSwFm8)OFHM=>{e@&=`w$Gr`PhVC*12K-cT2~#{KTJ8J!3^(@qbWL`_;U%f3W&1M|(bI<FbU{VuZ5"
    "Op{6CYEF3r+d|wlj0^@-i*a=2L+a6niHu|nxjs#i(Uf<nIRB)>xrTal4^c<1CFZ%!ib|F-x#Q1eLx|x@T2SapZ})&t7zbe=sZa0>V(HRhUfBR*"
    "XiTQBd(62Ox!MTQ=}k`}NTfN<$+IChw0XL`CVTvsGd7?Nv)Nz^{`EtS`vl8;(_Ow}YksiYkB#9w6L{U0%rutm7CFKUPTH0!#xRWQc#KjnVW({<"
    "u^G!+zi&KqY{p7Qa5g+yhkU^@C;N^S{^|staXj1X&tG1`dN1ZLU*|_Bu-}R7b__o_khM<aZ+r2P_i)y(45rLaIqsEw>1gKJlWktd2TrEKOPOaM"
    "el_UhJN(_=WZ9ew8__xMzN0PKY#09ad6xP*huq?Nzwx~5Y(};_{Mj5gScPTA@Q*2cWNn_e7oXXk|9BtcIqDnC_rGM>jrKHU7*~_QMHJhd^8Inq"
    "3yf!zB`z_BO&)i(sZ^&aS5xFD&e^<@%WSqS5wv8H0lG_~Kj*!i0^^8h4A75*HlYd$?6D`2l$mRL%I(Z<ce}%l)+b;_*;eI*C){a?rwq=^DR(%}"
    "gVy1^Nz~xm=2KI5(169P_Yhxs$RBKJv4<;?m}Dzvcp;BkkEn=YMANSIxs-BNxZfSFE#K)(USI-oTuezNlIq)IL2^vQdGCl=<8){Gc10B?nQtEl"
    ")16`bm%2oAu=l;m=gIR8cY3|m8Ez{Yk;WWO8N;_dehT^0Q&i_ob{fY)Zx^~+gA-PzHZR6Mk-CHgJ`QjSdG?_Z*AmbB9C4SYe9R($s6>>77Wld+"
    "ea}YpCY5xn(1b(vHYA<o3i52vKDsk9Vi2Pv>hcRMSVB#PvBUZ1_+`Zg*H>(Gb;UQ{>6hN**Vbd23;E4uo^?(|&F~r*+a&BMlc`UcJz2qJOfilI"
    "Z0%WEFP*Qg@JloJ%$phO-KMeFd%clQEq9K8*^dRz@PwCAgBvLJE*f$%Re6bJ-b8i&$2D|dhaG80EfSe;G=I!4NUTW|mjQ3HKfKpZ%=alvjU;#2"
    "4~ZvjN;O*MJQCZH7%rgPDjf7Z3oNk((R`8fcI;TTc+%M(w<eKvV~eeU8pQB$&d%y7l-Z1F!gBLNY}JQdCeeUF#L_5#;n7Fw$7LL{AFUb37IQ;v"
    "mFpIp@k@Aa+LOSMs;Q|hX~uh0;c2oQ5i!%M?r^35_>;#2p5n`vnPLABFWg}g{k@DCj-gIOb9$2Hn?w-D-?76}?{c+S6~*qVi04El^107Q-m?SU"
    "Ba(QBd~YFzat^taEMxew`t2!cm8W5x4H-&fmfDmJ)TcGOe4E4mmwCr8Y&tfgAJ;{k_gPwSLqsg8Rf@bna=I6})8{J6JXn6lE}Zbjh#Ity*y|Ef"
    "n7|(2b-B`lyogq`i#TpCGQGWGb|pVQ?7tN!&F8$Y`Hz3N&?>y+qb%?y%e>kgXS2qJ{Ne|m^?80a-E%(34)?jo2R-FO!qdz%f-Uy34eQMFWe)iQ"
    "OKi#Sj`p}SY{iTACY^b{?pmWG&ig9oEw1><f{N+xsmSsj;S+cHupgS?9Oqi*6CUzD5Bsx=)j6(nf!Fwlt@+a}PIH}K`JkoV?IrXwg0Jk!d~aZa"
    "PqEIy6gr9j7%;_=%(odg@h~6Kg4VR5K4W;pJ+8LUA3WttrcvThTG5>VC$A;XOC87$HscEmon~Y1<r<dQg6R(9W$)lQTM<DUiYxli&KQa-%B<-*"
    "U$ZF_97wf@R8~`sODmd?Vry#AiYFpEaZf~NTG5=sisoEixyF+shVf3I-r1hxG@)xm9lAzDa1S|FkLbxscKJFbZY0|Tdr*tEROdvK$m4_9=XDf?"
    "xc`8goouNU21qu8XzEj&tWKAeE%a}H_K3yCQJr+!(x00Gwn{@L(vV?Pp=sFri`;FVAG_6GJzz9<R+(C75G{%4XS1E*7VDAkQ0miy@2Ygkd6lA2"
    "pNpZ)E;OV$U5KU)187NicH4-$^x=qCQJ*Fhco{qF&R&x_Y7ZKd$U&nyVH)dA3iJbyxz`;Y^oZr2@u(eHZJtFIddf|n_oV$O@}${T<Cv}4ZZrq2"
    "L8egd5l>s2RW{_9^$B`VnGHB#BX(MkENfC~GI=Ht&3=!W?_m?!XDo%*CxR4e(v$<%q9Jw3GL=ncaMUz1ZAwrlYEYYaP8m%!LG8*lhSMH)xe@F!"
    "mTlH!mDSj91J)VOVk6mXJyx5+Ti(T5oASF&SZRrWxXX2(agK@nZC$>ttPg)%i?{5+uXf^)iLA65pPI@xJMe+MSsyB%ok$~=GbYoJCO|sbw&$#^"
    "L)GR-Z{{<{u+ahhYz8N6Ol|tJ&PFT?uREO8#<1M(Y%<_qsjT*5_JrC(fB=K*oHyVi1#UN<jmGk~>1=l-bB*V)wJEVCStf)WWT7b>vH^P>z&g|T"
    "&J?zq#Ad6q#?F-6n$0$6ixr-9o4Y+B<k_Ev_GXryS!ZLaFoIL|V56zbvpt0tg?u7lAxrH;3^8O-Y71HtMf<ShFEfeV4q&$zu-S2J_eu)v7G8Ig"
    "ahx`pl~!esiF{`)hpa=fJ^9j`ndWN*sC}zx{OP3>IiA(_paByocOv^7O)IV?j;n}c5+{6#eNJS*9f+eI@37bId~4%yZ;xlM<0%vddK0s3%f+E`"
    "b|tmw&$G7Wq~mzm5tQ4NRkq|ugS~b+&v*%|y_T<y<_04}&7iZl@lBvN*o=ogXJ0$;s%?4OBi3iGt1Joe@Q?2G9gkXQAKG&hcaTD!jd{*h&UL=`"
    "IolCz@LOm5zT5oV91pqGn+@3NCSP-#bB*RZ5BRBjoo2R|y5CdAb2lBikyP%WCr?p>&SdZ!{b)cvM$#<M4d_Z=-Z0l}<5}%)7uuCT?cZ$|K68gl"
    "gmd-_+0?>H^!l{N{nd`lwGq&Z8MdVreYk|4G^ZPv5Y12uyo64nMm?HTj@zD<CNPp#EKxu7h&di{x(#^H)81nvGHuQC_ThEfu#e7+2MS&97NYpw"
    "{=8@_X4{3YZNnorr5D|p9(MW;G@>(;!+VWmKJB=g5<jH}A92(XY_T16`H4W4IP52!bTYAQVW0nU*3lICB6awfT<@aLx#asL8@-LQUQQbxBb5&*"
    "_Cwk-rLwaRWxE&CkOp*Q7-#&MAN(&vsl{JDK^<C>5;BiZ*ya&-`${FpzL98NW}OeY-oH3%t%x`-Bc3~1>fLnZQ`<0zbRMTF<3imc-<w(OeZ(-G"
    "Eq+EF-lg1P2XG|`e8yh&8wW9tag^JETX^68ylw_D+{1qu!G9_67Pk67-g2rNoWrrOL%+mW9^qee{o8;e-o{0YU?SDHhc_wleNOoj>#fEHXS&+q"
    "tg*-q_H&L8S0ejQOd;3xe(f*rcdM^E-}^0by4x&qp|4x)i~i>OzU@w@Tk7k+&q>?!ogG3(RgXDr^=5W?5u1F91EK!#J?FifGoJJ(Q~BHxyzK{k"
    "<7k@FgIiham&~?1U(=EM8BQ;Tan2#k^D<s?6#wBiGQEnue$H?j@(X$1${8onglow536`76PXFYb<^F0K&wDimUc@rrp%>S24@2n4Xnybop7S35"
    "=MES7A}gI#`MY0n$ieKh6~8!!A_HU>!`uGjE@zqLRc85u)4bdQ+gP7FjNoHS{MA`L=T`5l<i@W%#bDjP;RQA`fe(n~%23~&Z&ThkEo6i1{hnIf"
    "%>6|3kAvCce_dcRm-)Fne8*Y-Wi(}8#&3-0I?H{>V&lp7LpS<~S$=4)Yg}f5hpljp>8v$_pdYs&nZuTNz<Cz9(FkUG(oE00%=1ojzwc3(K%0Ef"
    "To(ydh$F`X1}OcAv;4;yme_<NRwdiU)MvGgIbj65+~+P=`iEzYB9)=6vn9n&;JBIA=U*3Chhgk9if>G&#Mny2U5n3M<V-&{*M%;3y(O-5w}oc="
    "t_xk^MmM?4Q_ePlxu)^6?U^lP+L6~ScfMtz`mw~^aHqymU^{l%kTp(ZlcP9gYwB|W2kaU4iJjKwGq)J9yp48XQDuL9%Oa;5$6uDX-2xNHv%($L"
    "=a|P0a8+$~d)$Al!ryl1CyShALl%W=eAw@u=@(|Y%8ed&i#j*FdR_Lq(;q$QEYJD4XWbB1+Eg}Jj~QOT-!@`}t=Qll<e9-XuONw0)F9BX1`^L8"
    "TGNQW#BeF`Br}vI+(ARGpxpk%(1@d!xiMVxe3zKO2~U~nA^!~f?@=p+Q`QAE&y%4`e9ANKu^MMR?K+Qn&=Z!0_^l}?tWGUbC^j}kVDTgoNi65A"
    "O;tK_)()YIQG+<*XiBLKDK#;~64ePhe;vw0$1B)x%{gTg@;v7mOFd!@c6->po_2@jZnY{0t-=-yJmXn2Lqr&SpD6OIO@U2VZA-S>k!?0-j};!V"
    "b*MVWkVL+niKZ=$=|?@9kwQ;OE%U6sD6{?lp}dwHuq)+`VmKMZ5<waXTt;s?Fpx-MsLxo=IfgE@q9L8>L^Ddm?|s~C%guM0#ikLg?OM0GEMyYx"
    "h^7G-h3eRONAV;X6xoqxq|%%@4yVGwtTKvhuSD-8mfmb}G{yEJl?WR1B-MD7NPaQbbT&DTbB<zzb@;<>MAC}GUJ#<Bg`s!Vk_vmUA@t22<(M@{"
    ";1XiElRVQo?MU*ygI}$~cGHQXF{|vwCHA1eNap&t(@Z7T>6|i(&m2|B+n-{OKd{8k1a)JT50T0e*7yNYykE)ApXF^wv){`ovpG4Y^Q`eKb%&E&"
    "=RzO!VHf$9GyTa!R(QaFjAp0@oa|{AnBz`Q__&|?v?u-8-_7)}OMOqc$z9HIi*LK%SN+3Z{lZhuv<@ph;b$IpqjOy4JC5~7r#sJ0Zt)uzxWcV2"
    "@@-c+GsNwuonl+&S?&^hQsP>l<!1|>>i~i(x52M{)_~jh^r-I|O9Pg9)W1z&olDK~Qw#mt7VPw3Seu5DYfqYz%vz_I;~y^el%JXJYQGi!be;SC"
    "+Z*}E>%%0$R9|(43w_P+-QjjO+mw$T!g9A+m8nLsG1R{Hc+&6OX1Q;f#+wf31$&cYpq%$*y%$jAFSO-)Zf7*NnauTENjg7N^4LJ}+rWIAkmCz3"
    "vKFblMLKinz)<#kBj>!2HbgOiZy3hcm5liV4*MY~jHlQq>C59Ju!yE?B$a)X_+6+cerBIA-O<~d8C{7^W;lTDPM{9S{Nf9I=`6l+1=~X(dL(~3"
    "nAx_bDec+lb)m~OjzNLm#gVWMZ*r;as7EpdP9mM!)MX$o8AOR0^rSvRX-##K4)%-g%2^W#&i*0)7M5A=dD~En+94vW!Hk^V(L*_FH}Z`q&pB3@"
    ">q%EwhZVLU(8JmgO+(6ULsoX}>Juq(EP5?_ZOv}4p$5%4?4>MrAX`i$g1#KH#Qlz>%!}C`sFE(Q$oZakt})!_S%=V*9X4U1(IErQw>K*+^E(sC"
    "wLVW<n=I?mlE!>tRc5<3RLTp@cfF_GW-Q%Er9tQjG@vVW85Jm8Au^v-H|=~PnKmZqlK-;_n>^!2Pq^Q`_T{*_)@7#W+~xuE!>+T_*WBQLT<nlg"
    "dD-IY{${>Exy|J^X1dKeV0TKrk}St^#*0YcB07)|*1t}SqB{Sdj|Ps}Ij;`gsag!AGg0&kb%F%i5kc?Dsx^TDB-5pGUk2HLfQ1FhLqF1JPdb@a"
    "W&GeZB?DP*wngr>9Z@6_O{>8<C50wY;V3$hYaM<!&zc;y)atxHETg0`@ib$<Ctd4e3tbhYiEKwp(rF*2C5FYWu32QR_j%3;;(5us)TJ#w+3Ogp"
    "F_Lp3H|;?jHCa4p>Dlotwi}z>WxlISWR~su*X}HEIE4l(iuNM-mU}}USB*;t=ATa@%Q+#M=}$lMtw*`hv>rI9?35>*=|qm&kMz*x2$Zai#*jIn"
    "McK}<=G5S*wW&sHE}+0Pj#`I<R_E#gd&?Sy$mf{TZOdw#v&%GU6H5p39nWT?xv~ER<*mu~nCIPU1Gbw%RpRLv_Pxf#t}NK)YS%l@8Se0;P1t6T"
    "{uxiUJ$c{ORG~Q+h0Ja=We#S$LqhF-qZ$0^6=ZrLEs3EAD;>i@lbGrVJ~EP_v=6)OUyfs+Lpf(}TGEwb^Zn5rm-&~G<b|G6riC6ig$pkzJ8>D^"
    "=}$M>F_M-vp*B4kPDdJ$X+ySqA+1Rc{iZ-Q*z5vly3QT8V52jv@aIsmTHs1Qb9$)d9&n10EHsVx4K$h-^k5`UaT9~X-5aP`(|gx0=trs1yy9N7"
    "JnbK5naEt{c+_evu?mZwNRbz?+{=li0~c`C>%)9n;Mvz@9~XAMqv%7|`ICn|?pk-d-CwM5k!StU1ZH{Kxgj<Vytb+Ym41^s&a?{ig%2IX8taCc"
    "jLy^~KCC*;iDMY2?Z+B#p}^im(VHC(ro!Y<`!04YD;!IqZD>bk<sDo@7xtUXPPHrR4P5Z1l}t2+8uX?<jj2f&&e)d>E+m@2Y|Ah%A)U^&VH7QB"
    "A7Y^*$I_Dip~}^OCRDFv{^i~gX5ZS;nC|qYD^+PtBt00;WwhaE+ft7`cBCntX~z-c7)4Jy(}>n|A)ZK*Xh*RDR%u7=@Lor-*<LJj06K`X9<?W("
    "7)Se1O9}p8Z~D<Z+(DO7mkPTw(=-D0^8yapo$X%AA(M$^06F#{nU<V2(Cs>~!8})o{!*6Z#<9bIb7r~TXbw1zRgPw#UC9dhTQbm%L)Iq8>)GpI"
    "(y2!e>d}sx^dyCG6dL3ylR0f~YBGwt)Z>(CG@?6o37oCq@3$a{4Mwxr#uOVxrp;MzOjzgl*qrGO3Tx6fJF>$w;VJ#u+H9~fMJDo#XIyI<^FpQY"
    "LN+>tOp6S9#UfjUXS4yW*=l3z5YLBR$YMLN%dz}!5`P#Oy3vd6#4nbHykV1hP7Qy4%vo*?nZ^cp`={A%FxQ{m<@&H+7KNN+pUXo{Dd<cA`q=4G"
    "Go5C8mKaZMy0O~h{^%@!Hj)3|H>3H=WEMJr6OQ7rU081hUmF*8iF`-0!MRTLgx%;#9s1Cc&YW{3zx#`e-0Lp?@J}<SLU$H9B1~8%(2!^C&m61p"
    "wVfE{S)Xx_Z<_5l2HBIM)Pl%UejN6+pF*5BmXp3+*-yS@7(t?Iww?IcSeCX)iVjd~g%jyad+sKQK2+F%U2b)2sNnwWMyvB~$Cs-w^?Eb?%{5-i"
    "X)mS^H*yK1XitC@f;zpl>cLt;_uJ$2aNittoil97dSiLWuGFF%4|6uuiekC7N@?vbq|%Ss7W$-{t;P<6Oh6OLe2l{eZuWVrkr{QgexNij^>;tA"
    "S9r$XBaJxTFRxKQo`Ahib*#&Lz}j5GZLD=N|6?qp=)k2!aVJY$?OZ#treaS$fLionet6O%c-aK<O$;$ac97R~lciqIdb`q`+Ze+o1pMK#N=Ea6"
    "?>m`V+>IXecYp8)Zw<3zr=7&B20GmU-ZY7wJ{D$v{|(V>>q?ICgKK@<2quQPt9mSOlT)n09D^QIkN3EpNi;y=X6q3A*6pOS${y6^0zTl3^|-9`"
    "Oyk2Y^nT{~v@_gSG0&eo;Zs3|tD-44(vFsPW;%5#GldSJe>Rwpsm*81^J9AQbdaW_2R~3^HyYJFSF0&Ay^f;}W4&*3(l5eF*N78dNG)#TPt$3_"
    "Fcw&~vJYLxwH)#an(~kR*l%zC@Q|mSX^w+AZ(|yf!Eu}My6J3j602-XxoO<M8KW4<Wz^wvPMN?BoNxf2d){Ac%o}d?TaUWMWq##JKlc-_;v3I6"
    "-@AF$?yRvZv+Wq(Tb{pp&J+IWNweJJVIxDGt!u|KQR^Jd#Lx%bW1c^oX=mct-|=9T#suE^0D4l50_QuD>p9~$?lHUa`!6!bTo*fx`XrLbwVg*)"
    "iDiM+2ogn8-0fsGx!&N31?%{#eK_C<Qs@{ai*nrVMx*%0m7X-2R$LY)cY4x-W^8d3iPWJz7gB{%M{^0Atj;>4*===3c9>G-Nx!i(!wHgh{TNO+"
    "ZX$u-T;M9#IL|azcT9;sX~0BhdC+MtGsp(~VFUg!NDH<jj;C1Z8CRP|zGvL*pJBeB8wcIvBKz{affn3=s$`H#6LM`xk$c==Z%)~cGOr_pY-9O?"
    "rd&mTbO3>B)r8m(f&JR?KT!pCq#rpB0xH7Vm}#JdmfMkNf-_&O^S@C^yyFa;5E<%Qi$gu9%nQl2Dh2kVFC}UVmQ?nj>!~o2T|sWVeOlybhS8NV"
    "v?hYCtg|Ya2CCD9FgLR^WD^OYuDaJ1{@_Ty@r0YbpYMFdVzZrR6hHX2b1e_^ZMS;LX1wW^%HQtKY^xEh<tw2+--(5xW*7H=ifs}by^KPyAdai)"
    "%MeDA<>;`}T}E5#@+kGWkg;@O5UpszW#KyC)pJbkDSl>T=->WfJnLQS9G`WQmsslkzTtdZh0JKYM|{<dzNX&7Oy@h%f8A!FMKop-i%e#_LHZ_z"
    "ZVcoWx-o*GtRRIuIp%FlX9$~okDKXDD+cg5C%uoh4B`$F=*h#D`MY&^s#m-C3u!|G-u5o@{L#<7$ziPay)ds+=uLEHG<Q;sWL_nOF+9x2j%KgJ"
    "Icgk#cTK3-i+=Q?*fz9bL?yqiN$}*CxZS3#^RNe9<^q$6pd<CEIQBwLSKtF0@DWFRf=t`8#5gjIVx6~`<24>~sQGsEn02kjQ>GJ72HQwvBIyjE"
    "Egfh<KbkR^3~G{i@P~all)Hm7jwFNb1ljfN=7zO)iyf^+Q%ilpG$4vqCexU-{TT;_630W7nM~I(t61SUdef1ssS~=h4cTqmkilk#UR@kp!URs9"
    "yM5I{-}bmq8A;$)2mgL2%$TK6Y6kbvikd|4IJ!Sj7@wigcPQ~53cZ^+`m(}5jo~HBe9<T#v(!(m%NpBIohBRm><^N4k8;B2DDY7dSYejmdeDcB"
    ";d7f2%|+|S?7xWm+)UuQ>~xt?JY#hp3DZC|{~eXnkCx1(z+mEHbm;JHagaqm738&SMw!+4*F-WR|CoJvZ#DD^`tTPy#!-bkLeE>{(0ADG(`3*v"
    "$f86fa2@$}q}Y$hHYwtuIpp|!#9^C8B=S?lF;9_WOhgI|A`(L<=RXxu%&%z3uePSBqCN?<52sdI(vo9laHWa-Wpi#Zl_E+#REgdK_wY|r_?{MF"
    "&M(Uho-v8LO{R<07-cO67|TLi@QkVaX)|(sfX<w85;;yGmanMEcryKpSYD(7Pm#z2r12qv?%IOAwj`NmJVye3+3P3N<3Sqp7LmM6Y?zL`i~2l9"
    "1IAJs^0p5u>)1=2@D(C?fm*!G8G~*dc%|=9;RjUs3Q^%i%wyE%X^#2`@!Ul-28B9imV?RmHj;US-M&n*4+SZzFiW1mhm`p;g}%y3yH%dte@$aU"
    "=nO`)(v}>tMVQANMUgL1>ho0NVG5i~u5HQk<?v^<c!hdAK@BEz*cXXmBBQv3Ek4KzpC*>^?DT~YT@@Q7>&MW7Ry5;gcKRx@+`^H{N|Wu2#Bv+;"
    "nM@NNqZV&agJ-D4jWh^nt{T#o(`JxkEB4qr{5%+{wXLX5YdVJ4&7cmg!n|j(twMwu@P<LOAjs2?BZXF>+K|XVns7bU7#M0@^%zeLM$m*n%^e$_"
    "or7Uk^s~?(I}+-czj?;F<~z$nZg9Va?z9@a>_|}a^ZnKmSGm_^VNcJrz}+@yn?dSwJck{{zRF#=(+2DgSz?e0PGPq-nG$}+u+vm_Sm+v8x!pj4"
    "dBQ@sm=z{=Z+Ev(Sm5&>@iCA3huaLCqj6T@21~p`2!8*Quo@q5AX&a`juVXK0S|_rNZ_*khwKn>Kf`XfQs7_Y`4&0OWS{2(M}Y(W%zo#v*BirZ"
    "!fqd<8Q+t_Z<Wt+BTe{|L`sOHm_k=`*uk{rHIgYOlI4|aHkbNrq!wAB)7hBW;ge_vv|xZ`cCo;Im8kQ8Evd!GP)mD@hWtb$9wV8@NoEqQd4+gh"
    "rWQkq;WMImkD5G5Jszt>iucfv*DCM$3evfjWCG;#k&S3Z1{aXZZPW|@&t#f1hG0K*WCTe(LaCkE>my;NJ<vy5aTjN7%x)j0)Zm;xO%3j+)V6H*"
    "9@3ah0{2sk`@$)-hTI#X$@(EXzL<mFN-ajPDNKjnPhHy6ipeDLUrKGoZpQ~bnm8T~Yo6X4X7@_Ny)&3x?<Rr&5XA$)y+m>|HMxU00v9PrD+UZ^"
    "REX(%5M;P+qabt+CX(-M#BgDFS`Rvz;Qre(i3DyVjT@=O!_;MLIPunyF*M*>ik%d8w&2<oP6%^0&AF6B##4`*sm(RSa5<%3#~H_wXDpdsQMu3i"
    "all6@_5$*pK%UoA>Nx5$kqoZos5eq<aQz!8@n&E=A6w=@i$ksdkkj35Ep`~(W05;UmvEEY!?W=aXMK=(deVwuCZZ>)p;p;AoD1kgFb(iPn7@u="
    "GIhd^m_iGN(t;al!ll%u7wPmOo)OgHrm#lGhKYiED0KvhbY)18!LwtSX+Q4uob&qddglzDMesK+rPN@SXA-rz3&Q!3+bDEMIPI3kFcNu+iwUxA"
    "qd4FYvV4Xm-bjU4L%7a&Qi};BGL#hVBj6u_Gj-gqmCSxPIo?AQLpkK59P}y9gljm4REE%$NyLPc2e)y?YpKH|;0n%ob$CAs+(m6B|KDD@ide3y"
    "JR6Cj)|*j@*7A&Ji|OISShkmP!Uw3v3q&$0{Df=6o>Jz0lz1WgJmzi(v)?<(_dX8#94CD_to5gSfO3OW!<FHbP>xq{*vC2JgW-JWP9GrOQDk`^"
    "1wKe5!JdAENFJrc`zZ9*aDN^Tk#})8+nVK;u%czT$!$L6DVMp&r$Yv|(|Ms2pW`;Sd&u3Maf^}cviJYh%?^RGOQEgF^kNIV&7)pmnZLLqR9Q0J"
    "?HYIaBH4CjdzkrtoNQlXpC6KA9{U2<#ikKQts80|`>h|*m^^a)m3-q^6*s45G*FwyTttOek-|K;8N+cSIp?QtcY`%KY|wS0crl`T^v89+wFS#<"
    "9#-;cj-VbfY_<&*rt@#8O=P;?bRtQo3XwFVI)7N3-`!(XHdyR_(^%)VthWo(yq7-=lG}|r;sK92i9L=W*NLn(mg63GPdF?0lXckUzh1;{i(TV3"
    "OI_nHZVMIm)G+hkfcosT4>{ozi6hr`{A)s()|qKF{<H&A9L&7Xxw?t<#__vpY_`zlZg#up{N9!JHIaMF_Owf_%JR^=d)6bKHQObwbf>@DiWM$*"
    "i$`7PUmkO|GkjkC+DI0;$6fArgE8zjodfpfyU^b}=vr&BHp~r<;j9DLVs-KjRPMpFCdeSS4y$d2Z8&Cg%1oy!7qZ=Uyun30&Iw-z?%<>osK&RH"
    "*^PeGWd$F5JO9{~TW!f1NAMgC_>qI|^8v0S)5DAj9kt8DS&w>jBath3k5_0DX3*+VpG&D0q>~*=XAawvGJCPzUX(kTcoIn>g)68=bCMWG66LN7"
    "^H^~lum`8icbB==V3xB?WJ9>8Zy{gJa&lO=61hLb1c7d!%;$9AY0|lwlg5zm^=L!d@hVL@VxTZxOlJmiE$NJ7rsIeVou~l01Uq4o!K_ywo+gQ>"
    "L-nY@TdBeW^yDKua<S(e=N_-|sLSoaSEkW`8`<bpbfOQFf=a?&452<}Y{Nr#B1oit<y`Bq*c<%Af&T12KInza@p@J|#kc%8oC&|e6@Kf>#<Ifc"
    "zV3O0gzPl$=P%!6zWwP_`O_yn?8Bk{dnfxm#MKNYCSn51xs88#jRF?&W00SSc$z)5V@jCFn!rrToIyQ$N6hpY4|)%ayp?85VTlP5`92=;mZRBZ"
    "H1mDOwO(zW7gUU5rbT{7;AjWR-zPptZs?!Xq!UXG*lSBpvDiy#M4-_e=0>ie)N3khP9KIb&AxP|A2S_5qlkU>W~I+tEUa`ad;K)j_y@6xPFxc)"
    "k&8L+moD*1&Uj&vyQT{7lfeTl^#Ly6Bm2;eG+IUEhV|)=h&LTVcRsaSsENL8^-#H8?HDR-$}A>v0ar0H$Y(?xv>q${*54h#KASSf!#?7@EHTsh"
    "_VWQB2s1OyxrZiUf0#%omK$)-3wSr&RlOL;%{=XRW-x@qUPu?J(2bShtZOidwb_gKk=AUWDzjPPR3~u8JNYe8-YIhjHTm6cJj4Y&KqO1(LQF(W"
    "(n+FPM0Lh<#9(e>78NGZmg{KCv2dO{+eghemxAy-Tty>VL}(5h9LH|+UF$pMT2isfzs>bY3VokLPNFVd`8Swu=4<LOIHJHtZ1UTPQ&wX%TRGv^"
    "MDPu3?7+V+3wjLG{gNF99{e|K@n;fQOpXB-oI;_qyoUeMmY1t6^fH!NEn<f6M+B9lzzJ-#*nfP21HMGPFs(SBV=kZuzcJM(36jKvXh(YnMjUWs"
    "FdH7R(T2g)MU&I~WwnSeJm(^Z5agUMqISe7m-3xogcH$cEceTB%JW;R@K+_Hc_K{PwBs}D@Mbt?)hu*yUoqeIY;uL$e5cCT;WspX)~!BmfECu*"
    "k7;%w&$zIf<~hs;9Ip7=sTO;ybG+9jp>ub?!#H0NB==kJwV6I{E%v#<|M`_wD!Io49I?oI{LZq_Z)n3-FL9k&zUiI8dikmM`JKBRMyBru3MHL+"
    "jZ5hpW{N(eAv1W2U%8dP!erwcyzDubI?YJm^*5iOqGGSrywdS3G0i-0@r=QH69NVLMc2E&B7uJ@a-CPv-{&go`2|IG4r&gE9YmK9%e}+9R^b=_"
    "^mEVpid($iJG|Gu&h=4W^D*BrSp6ql<|1{Gop{`TEHK+Zjo%fh{NbA?_F9EmuJee&<kPNjg0jG^=7p)I)1J091@>aA6M5CfEHr{Q+~q32_qfyD"
    "?hgj@wt-@PF<ZTzk<_U~3=`R4U5Y(!FmY36-B7{Ivkr;0qY-goN}>rpD6tO9t-(eUdD#8Vbd&F!XAe4X)K-jT2y4Q$+8*C>u8Uphm*I@rX1g=b"
    "@f3u~tFi3&J}%@+c7{G>9fCJc1QQ9X{nGWWbB=eh%2wf<0H!#Uz`LF4VuQ)O)%GRFQ~vHjr@P9t&h$Nh_bI3NivMwn5BrO6dD<mzac?+RyFN_A"
    "e&nezuei!mgLhaoq$Q8rluZ`+xW72fZ#?2$NAscA@U&O4*#7)sdoHxdaZYoAZ@AFkoaTT1&OHtyiJ|;$Z>Cv`?RI0Gw=vZY{A@*t5q=C4&F{L}"
    "0Fg{JnpqB}+zh@qfuHQf3j0xPH`dyav-V}FZJ1{@=6l*LVQMj&Wd>7=t(a<sd!22m-#C(29ZRuYS?&;u3}$zFgz7*rHM}F7vhEzt0dKG)1uip~"
    "<*5-emFqd{#iTNdAng&u-QjoN=cAz-vegMJaJ_Fi%avAVamZDl<fzv$-G_*yIm@ldY%gKI-8gSoj@yZC_GOAy2qsncxyoR=A;>WVGsZiuPNBOE"
    "W`ADvm{s{JOc37ZeBbs}|8|j|yHMC1`intgX|w0e3FoMvwi?sS^c!KKYd!ClP+QFQ`!KOG&mA7{8?RxruZM^wE1U(no_wF;gai5BSJ>|2a8ecm"
    "|LI!pajA2R<7pqGBhA@wD_-+5W*WRx;X?j&6c>5IYpw7>3msw#@7a*Itx2X&u+eye8Mn{f=!>TDnWOpIWafKqC0>1rH5M4?Rl5!J$g0$1OE`<1"
    "#$UGLX9I*5PnJX3W;M2Z#=Qn_D@o=+_*t7nmV|7ud+5ugu+K=Ad&FhdWoJ0i9;6n>P>1nhI<wrN4CP`5F)&=`bb@5d8H0({<JRI&+cVdm>~SPT"
    "_T_}_S#BcPHm689;%=9QQ{mg(7p_(?lMzh56d0iG`C$dwEG%+Ym>4=-$!iveQ`CoqU_$eN!5f6;o9$*xon@ZKD(io+Z$GcR>h*4Ns<Ykdd2_8s"
    "(DxRFDgR&=FUV^KUE!RkJmh*K+4p}w^FjMig`O0c%(0LSWe~gt>2x?<5%_uSD6$Q?rgF|!tg|_*y_5rvXRbrpVmu4Hj{n!vc}G`WW?lHX={+}%"
    "gd{*h2%!W*??@F8EP!Bvv5wfwj5;$;SEpF`6x)mqbu44SI)VryiuB$g5L$pFkdQ)vkdTDzk8@`JU@e!rAl&==z3(~u?ERc`n&5P#wR(u1Dqy41"
    "IIN*WV9B2W99KH~HJMeK#ukldt02f=!pI|zZd_CXW!mTY{&H>BNlzE$uuHvIqIsC7w7U~!=4%RfD4&gf0^P_<s#dMS_)(AYk&-#39NzZRJb~Ah"
    "&(rG4Ne$+J<r0+52cB(thIcJ}slo0jKdinSQwB$MQN>!Plj=d4a;a4+d)13#^+mdcOz-V)q!WF;)=y!mr?$+QlE^?}D01b(Xhr2}^gPlgRq3G0"
    "^oq9Yg-hS*<N8z&YJtC<k7>TX)P0(-_q9kb=_ysp{{KoX)jplnUX|#A&S<GhwNEu#u44cG|E37mX*35tr&;d(*ikiWyYg76?!2XZsuc80?^}xF"
    "V})^tPpyt=iS}!mR%oUEtrE@CHqFyNRH9mar==>sR7EywiTZdJYK`SXl|(pJrJU9dWl*Pj6>F~!>I)s#Q`)HAvN_^jWpY7{+N=}$R_FA&Dzr=A"
    "Yl~_;x4uPX+M;z@qIr5<-)XfLX{TOu4X8zDRi;($!Kl&8N@caqYOh!6`}C<!Yo$uGQ*AO2)e(iT+vkOrx6g9tU#UzvNxsx~UB!>OiLILHQ|+aC"
    "l5cb+`(@|%ZJf{*9MKzG)NkDTwqM=ZtZUh<$DF(Kr7Krg(Wp@*xUx8#2zt6IV-x0~j3xI{9~Q%8S~QeneuJ3DYy{!X2<ztlm1>P+t40$|3TM=b"
    "a!uh2-OC%A!w<TaRo;zR&y_<4S9q4EMv3IP!gviOo}@~mTD_=HqG#-1^Zq%U5*d3SgpC@-5l!Mdjb)LfkDXp|?$Q%=N<Y^c*P=hvaee5Hr8a%1"
    "R8~lO*1zjAy(RO)+mmXUk|I9Tl`Qb|<`~NTMl}z?AnN=So6K$vr$pVnV>+Q!pZeCT9mf@9qk6DckyI($wG;DFUQjzuJL94kdv%r17c9lohY4gb"
    "fJWK*Ycwol9sS%Dr5O5Ap+0O@Pr~ToHDy<_$YlT*)R{a_jf^H2tD}aw1F8!n8B0E+xswoQKNVp9&}$e^Ka2}>t*dMWTt_?u8O=EEpf^+K&N%L-"
    "6C;`IDfvCRg-GtEO6DuPmBHLk5~JwOZFJ%jlK7A)`f)}#Q^0)$=uV}^6Tt&?V*=-7eg90?D~vz1P0~)~aYASHiR|uAVWW3<?b)ub)azFq@@d=*"
    ">hxE3tB8*@i)uZ`Ufstw^(B)cdi(UiPMt}fSc>N<s%5kNd?1H9|MV=c|5rk|jdK0m^Kqv=dDES2ZX}wC?rz$ubaI)>NnK5g`eELLT#R>@NpDiQ"
    "(v`1J0^~8BeoP>QFwW~r+SA<?ICEI7Qlmao2H$I~?pA}o)IeTQ7?qx6YtTCy$jfSzrP9CE5c+VndleqyR^IS$_DX)_tR7<wkCM%Ym(I{HSgIE&"
    "(W4}C-KG2W*G_{mLe6-11+P~e2h@otG=t~Wl?58+B#vvjmi6l9z4b+<@u5!ZD>dl{mFhjUxVOp@kO3z~oYb9IYW1LAR-GQxT5V7o?dZ)*>PRvv"
    "+)6I>io-}icc{IyyFT#r$Oe7wzCoM+RJn_?Oi#N*_@I_5hjm_&-9V{obyCl$S$lL;pKGH^Rphw}^E7T!3{R^<m$Ob=bXw~Ln>BzMRjD1To%m(%"
    "_z-rgFUQ?AX8z=kY|&3@P(DVPlD<$+4rnU18pnR8lMQutPn{xMKiHtoG^!6#o^0zxor0WF6lKa`k4&LFd164=P-jlHs#S~ixf*1t5o3%PPY4QF"
    "k=WGomDcKI_n?JvP{-WaP_A=&TG@P~CY9-F4y%ajOF!k?N@1Nk@{^L-rzG~OJsb5W)@lgV8ix6&Yh{d!aPsLwR|a4SB)QYJ9nCVYX`ELR`(>1!"
    "cpjupn}{Nb2Hh7Jph(tg9`lvOtP3|sg#bsLV$_B1^dgsMnalkY@h7J>=5jSN+%JAsy?|WOxr|UQY7mJ)fD5{)8o}LK(iToA=sh*L29d%q^jI65"
    "@@!?umb=sJSvF1lI*sBDJ<Li?;sf>Kd%sBr@TQLF9c|D@8pC%g<Q--6mh62R8Ul|5Cb72sy`&#C1bD{tx!-$Nn#m$9(lLFlgW9FNs#mF+)u5A_"
    "<Ug4_>-0}8(K$7#RQvUT;BEi+^$Jq0XpX8)=k-Tz)9X&N*yz>cVFfW|)v`bB$fJnCba1!)^_<ddUQ>~$wCfe`cR{t&J}kX`UgZjPzEq_w>72<z"
    "Pfq9ZwhDMpUHC|4IwI+B%H&I(l~Lc`P>}Bw!BH7?VKDaJr4scOENFwz+F<wpe(i6AZEg1VfZ{eNYlCbOO0r_ii@j9s_*$JPQxR2~z#5;gS*~I{"
    "->Dm4xX<@L`dl5^?CEFw(+03cg=|p{2QHnF*LuHStgi&aBxPwL_o@%kr1FFs^t_sM3%yfvlD8;GECX2Kc`l>LjAJNQ+Ju0qJiuM7Qyi1n#skbJ"
    "l!GkOZz$Hi^x$nmc$_V=Ddcmssy#*AtjoETzSJn|(y5op5{;)fdHgzHj^Fk)lg})=v(Rf+Q>okYIES5rcN-Bjb2A5YRFCtuju5Ir4B%OR@@-CC"
    "D^v3>_i6VYJwXBkS*1l<uFut|7QLzUG8#lKOLUd%8^bK;!*nfEg}Y&`-m-fBe#J0Lp&V3$eyJX;(<z_I%vK&hs$P}aqjjp$AM~AeYpD)MDpMbx"
    "P$<=!&Ne|5b9h=;FjGx>R`q&Uv-v{#%+Vxj6ph-<IWn)!YQ3epn&ryodGBBjs|!oA{u1oSd3~lIHJK7kq&>f8v!2irEp$SYd4;k`qc^`(rAoCz"
    "JG5S(c?YxGvr=g+cK^BcwHurlI+8!AC$Fk6KdOl5-D!9iN0h?LYEg-^(XQcl8pvnvJGJ*@i(ZfvO8Vemv`P~KZJH1WWk;W<T4Sj8YB+(tJvNZU"
    "azDRElg4P8G>rb(Gj$7PnnoJ^nd?4>JRbHr-SwC5_b~RAKVP-l39$A|9^ncGm%nt%W*`ZQr&w0cOyLJLyHB}E_i`nL<S?3Z>c>E?BcH!Ib<FB0"
    "y9tbHkV_ACsw<Uxly0O_r{9smon&z%Bgp5dZu2STm6$>@gQ46`fS*yJWOnLvMsg?TbsJrn%~)<`BA0PY1*DNnt3Kob`nuc6sB|-!?VP(|EKvc|"
    "c$iiNsnQZ|(sb(eI~MCM&t~q{Te@3wDAO;f*HoWlUPX`_=tm0uSf@5miEZ$%W}e>B@AVs1=qpv|4F#C5DpjdTKPra5l<jHi?<#hG`trTvS)zeh"
    "Fa3@N@q!BYwI&hI07Bw^Xx*<Eeycjaq001=+Bv!AS)G;L7`2+fer1zP6t8HJ0_^qfuqTV0NjQL2DwWOVj(FC@xUOw#Q6~;5gk6fjvSYgy%1JdU"
    "oZoOn`7~)HiHx9H1wKXoyQFBkutm_KTCG&8PH3(7-|Jm-J)`AnQi%pqsT_`b4>6hjZFa-j&uu@~S&d<3*z${+#1cwRf@C@mEsOK|?}S{6piKGH"
    "YB-}9MjtZCp;gyX$ZhnZKV#|Z>CO<kcs|Fv7V{OPGKvliB!Uq{Gl2s7Gl(3FpfH*Py271qmJk_10#WqlydI(--Tbr)CD9anqM1U2tBpCtFp@9S"
    "i*w2%iQZh0WslO`IbhH9Ty^7&N_9vjDtGQ*m1|L7`piiBM#ojAi&~>IYVuRCy?@?MDUngZ8?;)}k?s%Nz{6zGiP3~`BNKVj5=w!>zyxN{i;<oq"
    "fH{EiFm2X)S^T?_?sdv?U+)!+DDW^1>c@6X;4(%qp0Ny|&Zjv>@|b`zbv{*&Pu@al$2pCoNge3H&**{CIW7mL5J-%Qw9fWh)u~j++&R2Q4=9#>"
    "I;{oT=To4q+M`9T8SPM+j>+;mraNB68HEr+Kh7zSEh^xgCK1PEpI{m7V3o|@d|Xki)&_0RRxNR2$!E@3I_1<q>#{GZTJvSZg;bU(jD!9TM6p@J"
    "sq^gA8I^0ND)f;K$+Bn-8qa<$QXz+w%?0JS3sUONI$cJCQ^hhkppHnxT#G)WX2p<CCf(hUnM+4bDT6FV(u>Jl&jq#UxquOQ9<f7?^}G~-zXssB"
    "02EReH7jg|>O4QRL@(<-?a({^6gRpmYoz48+OH>7q7zD|P629k!hP4)^Ofpy_v7zT5^FS!H1ChjE1O7$AZ^fW!Wc)h#<EYNU6WZMs}aYrSNZhh"
    "FFejIg!3c?Y$A=Gp0I86dLfe&dXqT}W?o>l<^{$mf{Vu&Mn<zyP1^5@U3-psHa3!LqUNRD?OcS@YPeJdM{z=v)TX~Fj?uL1|EJ&?B_s8tzrQiR"
    "rb5>-lRTeSkK=Ya^MJc}2QZ7-o&(vhyR8<|%{;4#O!uGab`HsSq~>Ft!^g_!UUlU6x~RXZR$pkV22-g3>$P5``cVH=fZcjTKgrauXVj!k%4M};"
    "c~DFB2c6ajI-w^O<b6r2)t|T3hxtn237ye<s@22lL5-&HtTOqxVtGM5cwMil8*6+9{E*svRl8h8yruvjs}px?hsJ1uUR9m;%Tnge$uom%v`@9N"
    "TRM{OHIg!g@{`gzs_wk6G>j2irxYGjAMRI>&y>Vjnf_RtaA$IupJCbDMkGOUsnlS1-%1_0U%9N6WZ9dAs@Ids^C|d274ntBX;LTJW17bhURR@z"
    "Dx4Fl)B%NYLZdmUTvCZ)Dy=GToidB>mE@EDVx_QBWBjabR1t4GgVX4+?Ri!0Db;ZAt!&a~>d-OW#6*U9z950dnD^56@;Enn#-=~_%hIu9_)t?A"
    "&vnezFS&^;xl3b7U?S6qW&z!ZAQ<0}lu3IgQl%U&DxPX3a#30IjBUy6!2}*x0dqVxv{?VrZv8_U{7Ee`;`}OAXq8%>ls(Q<i|h3-!4F!h`Fc@v"
    "^r*UE-kbe;%kz2fDT3c?G+T5;bM?8FX}8v?H$RWqd#=b&`!et0deNj&)M%i4lgwZJ%Rm<O8qT|F)GD>}6ql(ty(pq1?dd}w(mi3?$JOE%jV7HK"
    "?2NGvB#Mr7C6}?xVhYbO*-xH6)TuLZ4CK7}@Q5;5s#?7$%lK?jGRI{a<8i+~tg{)x1`Q{cRC;lx`-rE<esylQGoz}t(H%!CoC4W}Xp%AJjAgd$"
    "-0I{0%T%5`G%T`4(m}0Kt>QSRRt2cn`wH;BS8D6DOXgg(o4!)9uB|q^_WozVc734)YGeeei#o1o{#4oT+-PE%!$Rc~%3Z9`)vVVrzSnN;P&VuI"
    "S3apa(~!zA5*QBH^dOlMca4U*f3;Dw{r+99EQ(d5f691>Pya8=ZoZ76p6N^C8cymmHY%G26*x<Nw8ALSuP|4<)RSswe+*@<cjnSwpQof^8O|4!"
    "#4EayD8~7p8^aX-=qcV3eXM=1bZpi|Emky^FxjbCB6-cph94=E0~*M3nbO~r^%}`u%_56rpa&!9z<CWK6LXXI=3y>pIw{1H$ZT4S`4<SG&=Z!s"
    ")djeMp(J7IVkiZyRgBkDt31nNRQgh-vPQ|oF_=xdnn+UV#AMRl{ToM5CX!8y()iS8W25{w*riNTh{onKQ$4Ym!6XuS$ki-ku4Oa8IaHN8t3B$>"
    "X{EDMWjdsK&k1dD-^gX|hiy?TDdZ4NFOtY1iy<^BgD?isq-f^>+sV>_Zhm^iV7I4z3!N~pdW%mxEX&x{+0T<1&d<!nS=q5kPL1x*`wC&2XH`Ge"
    "MQzkRJ*^maly$x^3ZuTyAf3+C%6!lL2w^7SOmJ520=-KX@0EVm7R!Hg=Jp+RcW&2tb$6YpJ1LB3B-is81w6<-bYzSZMJ<J8=?<IU_NGF^dDW*{"
    "=9<pO$Zt^?3w4FwP)9DRADa}#yko{H$zYpuIWF53U>b2DHEPp*p98&ebZ1CBeaUfVwQ-S$5l139<dwbQ6+wlz`uzQv%)zu&Wm=;FPB`18c2p_K"
    "GyMk?$|<#{Nf{i{6aLwr)dUu(8?j8H+3VXb)Tve*Ri(pf(h|?UWphknRB4O0s*CUHIHZouR}`-u85A1so;_2-lK;z~R)SZMT`@w*-ww|VOC+AL"
    "PPsKcU6ZS69i5tDRc_g#<Z#;%5>L9TN=8@BAk>vDyG1%utr(xF#rbm_@ViHfCxaM5U4KcXMeT^EJ-F_bKmt~oB=F6lVd3V1JLBne<H9${Zii#u"
    "eWiMJm`Wy1O2PiAh-^%$jbQ7+o5REW_i68ccC%v1Ac8P@A8Lq@{&VT3o~MpLG#{V5JoG=#D?O;rSmxe37vqgsezjcVS)^z_ubdfjS|7@8n+X1!"
    "y6(ld$^qj21o%XeR9B4-*{lVMVwnn9<AkC{?bHd`q^O0K6eBJ4rp;5h6WF2tL~#Q<)s9AWAcP_+^a8coqGkVk9_nPiK+|6>>(-{7>O+vu>{hGO"
    "jY@P#$CSy}8pJu@IS@h5z^lRk(^(nM@1UwQNxgiEpUa<PZ)sd1BiJQ!-1B6%?<1Dy^`K{&tChrlP30H9iJ`&Wn}Zp{^-QOW>y3Gyf12V{^aHxq"
    "f96w4<AnNn&aqVRg!7VH^^Jm9#cdR%CY9@3y{dVNWo_iO=b=mBcESkdj=&T`d4oKRl{4BM&PHfUCz&QC@Q<*|F7zdZ;UsxCKZ0FKB$9sw!kEBz"
    "o#BkWr90O;d9_8|sC1`91}|N>I-)Z<^z*u<9YY8>$6+iL8p&df<$HzmldHGJ*|9W2tIQG7BI6V`>71(6rX@bR2r$vfJ`FnJineW0xc@?4_-rR5"
    "CpeoT-%}fQ?zO3qbWSOoBRZ|4KG(Jys!f$TsaMpdiHvGl9Bwq9B!+vpI)O3`A(a9yD3Nqt3<PM$1nLyec6}MxuCD^G6JT1PtL&G#z%Fy8&^m^n"
    "^bj%TpLKnqNvrgcPU|=RWFOKBwaO-870#Qf_l$Loj>>#dXH=nLRlCQxTqjkpWv(!WaM-EY5v*0Qt77L=uO1wC%{&BSd@NLeG9_}>tIcd8=*U^w"
    "Sz;Mft2WzHtR6Hdn@Y8FMd_rhCqAokRcVi_^O@B7T=%R_yL!-t5Z-KE6!Y6ayfRqEogpW5IpI|Jv)1Za21_M%@aa}(Vo9TrzC@EoM>^AiE(Exe"
    "wN7|WXSJ%ePqCD1n^t=Ev_?NEloe{$ElOuWctrSdHS3~mj?t#?^&lq|#@AY}h3ddYCu^S38s}Q?(N?wT@9NJEr|1Vbpsu{BuKYvioFRHfMu0BX"
    "1^4L`vmh*#%lSXG^D}b2#<(sYg%O}W4g4YUISR=Qtl|2=54_DD4Pk>Ol7H#Ed^Wr^tQ-5)pc=L4h(6UqRcM9IxRy|*YJI0o{_R*UaGx4|8g*Ff"
    ")q@hXX|>kqxTGEWmnyVWX*7jbglu&ZP_3HuwX;K;bWBBT_L?&vJKIVXj(LWx`rN4hD4j2r#ghu-tioBNvs$GDr*z+>5MsHPX(6_6qTG2b{b<K5"
    "PAH#7U2~};p2S`aAkvd7ZRW>rI~NG2z#V4h0`9>K%Jn>FHH8p{@&(}(dUqbAH%*G<_{I3JUQ{XBHL6p}qrH34$5WvcF19WTL~$+A#5wbGuX<4G"
    "-&wXl8RylPa5@kKpKUjJtrAZ@c4tqe(rbmz|GN(twFW}V6v8R@0@-w+ox8D%HPYYzQ{D?V%ii~Tr;K-Sr&O7Yt%BbVWlnXe@*a7kbIa13r-s=x"
    "YAk?El4ytdLCjT?ORVke!TjA%w|o?m;dNFAdSiaLBElIMd2?WeBD_~Ks>de1uP9!R9vo_HA2_1%&dS@POjc_$`xJC)OG<d>HuIeuJ)l^oAIuDU"
    "xa}$i`?THC=HoCnZy^KOt{a@lT0}hKXmF0JsjiRu<og>n%3Li`7#-)E&^dG_f*0L!@EEadj+@h3<TdA~uEE&OEu(>#y5sPD4WvTb+iYvWQpJ!I"
    "-R*)=8<uOjv7Q1ukQ!x-rLNTaY^Dzl>U8P*dOZH|mNG3;Hh)r{?|Lcq-4;>&S$lL!N3~4$J6+HO*F|iWW+$y_E9=yUP@amL*I-PZGwMYc*T<H%"
    "jqpBsC`K4cW@&s)T&~vw=4v-xs@SQ&AxO2(n@%wIt1>tzn`+xOm?9DgVZXNOR@sbbgI*$>V8S!;y=YdD{o3eSj_n#b7XMKktkM}BR}y~=I}_Ke"
    "h1#y;I;v7FQ;Do*ZS*v<&5{?opGC^x3k`Ro+DL|wfq5Qpaj$-mw_3Nxz^{3i$(~)BP8MD1$FJz-$s1$VS`zdxB$15e2F;svFU_v0j5g|LXmM-~"
    "A1Q*JuBSw?OJ}t~QT(L+GXLF@|8Ydt%eYI|uv3Nnq<GH7uZw$#eOk?Zbm#A?R=tL3tL|XFj;Ky`I;=&`4ms$v;1_)R&xy3&F-A6yBdXo<=q<AE"
    "`$r{XS-)!cdmVG?)IL>PE~c%Yd+%CZhfGO*C%Q}*oFo-NRdPY>Qnl%XI|pL8f?KitXgdlLW8x2UH~IXQMqR;R+SA{Y%|RaJtn%DvVO7L48p|<v"
    "LvGb!RqAV9&b#_O8`Pggs?&cfyAU?{7LjoJCf^)8K~Yq+ZQwpl;Av$M!H=m=M3`#&wf;?E;10&Io}JEeNba^OtWu9Lni)Jn3O7@)={~W(oEtm="
    "{e#bvZ_q*&vP!S&f<DncMNm=jV8{^_>qnn?4&V#t_Zq4C&s~p(_T?@Ha})bD+q2&d8p3i}FWiqjPqf*#w6Uzv75+Z=@I>(aOeBn96f(@~6H|p&"
    "YdkGF>6+|^x`z>TbVWVXS%g<|L09snB6v&F_{6yprP`$wvJ09c(>#Me2Ft4q<f7{J2m_q<VXnY`>kmj>`9v#J?%m{XSgjd6qfvaUDJ)ZaS2*S?"
    "m$WV^Q5Q6gJSY53q8}MFsE7A?VNL}xU-)#w>C0ed(59h0!R1WE?k?L_m+W4JVSakAQBSP%Tc}ojp?CF}8uYC0AxH)vxR!HVpZm0}kXl_q2SO=U"
    "43!0Iql^k}v^7i4&GhWu0oNkxwN6D8YmO7c^ZKPF8W(MkE@-JIOLzHPq}i3+XZyUKIGxcv$RPh2E!lEC7iC=NH|a??_wlS%Z(iy3$CPbaq@{XG"
    "nG}2fc02XDihQO~s#$!e1{vcemWOoKy-SPrgYMRT&DSQq?n#JfHfx1)*smZ*^qr1qi8gAk4(Z-Yb<Zt2ths*obmFN?x7hs}!P`p2^0j@H&P(o9"
    "8O|>KjFpPzDUIT{O5j-~aZo+!%CA_asr*u1`CJ1j*94=#b(tTvN$*fD>9l^5y)kx{+J?9yX0ldEystLBs{|T#Ioo|3p5>>%*CaM+r4G0rc^Ss@"
    "T&+C5QKFx8?`4jO9?LimVmIzg)~i1ax{4pvi-)*}M`_aC+`}mD<Tma=n#fFs@um84$P<Y-VB4);<D?!Uf!mnDeazK)ed(?)^C>M+0@=Kz+gYKx"
    "e5ap0f%l$n<A82vo1SEyp5dH^VPuo@PRO~I0I_uAtVR>%4Er?W8~Y@979|=*keS$1Y<s0fQtUe&<2|+VsGk5QWJHJ}R_d_!>V7P@@t@8MVvKZQ"
    "I?+UbkE~;`)ajR<HpX@*gJ~Sq9DZ~bk8PW~ifT<`w|+^be&x*dh>XqAU3ruj+*#I}?F!PS8~B$B*{2a~)j&RGi|+6_-C3o2H(~n}dJxJ?hA_lk"
    "V6kL#l~+TJDj=I?jqtzcDB81MW4VQk%BBk~vOA`S&ydV7YSqDgr11!G^e35N#4?$k>cB$%n_{K%=ghw(bmFWgkwY#u%B8m_+7d~yy@T{5k3pCI"
    "J`FnRYMnW(3Vh3A8oivb)ysLwcLAn^rm`;mquANZrb(k&q$Jm9OEr}q3}%lK$zl@S`6G8yqABk4>CH7HGL(*_Fco8Z1?fT&<*wz#u{>)@qB(qC"
    "R*>^rrw54S_m&WGSJ($K;{6Cr=d>BG`JHBUnj1W$O5JX|Hnd-l>zqooLjP1e%X~Z1cAu-3$&}N|^qTla&0w*@c<$0OYVY)m&ew@%w`#RqA=plg"
    "k7aJiKPLSxVS}c+!go}UFrI8|f0Xqa<2mcv>aUzxXH+nAtZ&t2*gi4akJc%nE#A~N`xVX*a;esXWHXQ&O((#k<YQ0T!vskoBDr(oJ`HpC;%>n)"
    "WpT>?o*h`M_C(W{I^{8!AZb*{YO`vc@J$M3DpgO)Rp_0Y`Kp6a%KSUqG@tJ;^>TMA*JsZ6#m!1xpl0W$H*2f*DTWW#;`xgMs#A%3$wPQS8N8_|"
    "zE+!T^TKwu%HD{h&b~<{;JSQQT4YmRc))w@p-d--^D1PdlOT+T@Ivf=l6Lt9q0@e2W%}MYOK0Wy?ooStZSTTxpD~zg(X`zJ4k;7sZVxI*Bt}#+"
    "4LXd)>ckH^?|rfH0BxSK*d6xu?ham|fS;dxRHX~PIU$QwcOYhB-mVJuVm8<MOxoVGt-79cwnz0!c~@P1Lb<~@VLGL)%JYp-&0dxD^`vT}I<ZW#"
    ")O$6VN(AOVv%N^Uu9n!ncS3{Q_mfQ)m9n|p(Ws$mc6yq>JDwv^i;`FAly>NQt<rLRr5deN7}iN1P`y4^3g4)w^GT}J+0}%;yce-Kxykp?NGa|H"
    "`%yK{IdAh`(`v?FDw9fe=55u<azEA+Zt-MJvcEkSW!&co`ulDR%b2z}%d?MDmQ5Wr4R8!yh^Gs^nM|pM(9N}`tNgo<pf@#Y(pjIB_V=E$K{JSR"
    "&Cke@riaCHLDsiqkdE#3xzF9Ww*N0Oc1=>PdJ{_zE~=2V8sQy;X$Q9FE17PwDM@P-!?((3t}{<h=mCYZ(Cc_}`q^ACi42lBVcUE?HPOLov$i3k"
    "K{;$x0g()iI-d3jo%omwx}6vjIOP=6TiK>?{v7>syX#2CNFCR?b|%GgIJ_}sml{-|I8LZWOFWxyYTqd(am;&z{?2SQmd}dN7m{D`Pp(RzDnK;%"
    "g-lPeUb$N7#4(OKujMR7Z9Lc6)XLJ=GeaLso8mW^Z4o&gb5C%A;(0?yC2iHebzV!A$5$$Mujd7gbzV~v2{iadtsL@=f}x%?DxdbG6UKm;>w|qL"
    "*HNu>WhjOtk-twYq7UKZlItB(rdNqJX&mI~tRzxg^BW!<7QBxz?30P*#mJupo0UUP&ls3@%ygV`WpG}R9CRjY0(*ROWHPfO>ym7*im^{i+#}zP"
    "Ws(*s=)RRxI;Dd$?aeX_JJgP&m)^hwDsaNfUfoEE8f1GTXNRv%n&4??n~v3~8*P$o)1k5Rx--=&T&ZExlABbl-Kx`Kr@!v=)2Yrm&xf_mbAxGw"
    "G9={2lo*DPNf_Zw2_&XYb~bG)quHauoKy<GZT(rWi+c$YE>)b{WOFdv*F20?+1apDR#_Qq?ToY0_ozwTSnaIQ&aOd~>42vXY;#%c#b?q|+2nJ-"
    "%Lp)qYK1Z<yk~NQw)u97NM20p5HxC|C0z#5tOVlN=JTlpB6zECO`sQ>Wm6P;E5jK@IQ@v>UlFaz3ACe-HrXd)UdmM8GMMh)e~@IKwI#4Scs}fy"
    "SH)2r_H$_%yOhHT<?)HSu}lGXtF3WzwrNY>=>KF}f))pV9#QBgcn>mt&qsxS`;QVrvOBcStLy*v7#5MlMDF2c+Zh+=N(>X?zmB(=S&i>*3vqh7"
    "WVCmCiULk<uTeOWtd4#y3VsoQI|9dK-|J<ZR!{QX!L~8JAY_g1XQyX9y0JxlSSh;$hB1&3f^@o6ugncrgdKAC-VQ}kt`LrDuxr1z!?@NnFZpb6"
    "LTpzKYGUA7&G0U=B>20qgW6<TK<x8cE&Hruh#)rZmOu|D^HgaX>6rg!B)y5|fylon*<{c*ru3o2Z<<QAs78${Ri)~+L6O8p%?cVxDvVTy6ZCJz"
    "G^F1C={*?rM6gwnPP(`Ghi!<dQ8IPDX*Ni$BB)mawVp*e>}=*JqA{1?5#LOd;AD*usv?&L&8hwW92+`@"
)


# ---- text width ----------------------------------------------------------------------------------
GOVERNMENTS = ("us", "gb", "de", "ca")   # the order of the columns in the warning-signs list
FLAG_KEYS = {"ordered_departure": "flag_ordered", "authorized_departure": "flag_authorized", "leave_now": "flag_leave", "embassy_closed": "flag_closed"}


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

    def changes(self) -> str:
        """What to write so that the terminal shows the grid: the rows that differ from what it has."""
        chunks = []
        for y in range(self.height):
            text = self.row_text(y)
            if text != self.sent[y]:
                chunks.append(f"\x1b[{y + 1};1H{text}")
                self.sent[y] = text
        return "".join(chunks)

    def flush(self, out) -> None:
        text = self.changes()
        if text:
            out.write(text)
            out.flush()


# ---- the globe -----------------------------------------------------------------------------------
def load_coast() -> tuple[list[list[tuple[float, float, float]]], list[list[tuple[float, float, float]]]]:
    """The packed lines as lists of points on the unit sphere (x east at 90°E, y north, z at 0°E 0°N):
    first the coasts, then the borders between countries."""
    raw = zlib.decompress(base64.b85decode("".join(COAST)))
    coasts: list[list[tuple[float, float, float]]] = []
    borders: list[list[tuple[float, float, float]]] = []
    lines = coasts
    offset = 0
    while offset < len(raw):
        (count,) = struct.unpack_from("<H", raw, offset)
        offset += 2
        if count == 0:   # the divider: borders from here on
            lines = borders
            continue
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
    return coasts, borders


def inside(lon: float, lat: float, ring: list) -> bool:
    """Is the point inside the closed line? (Crossings of a ray to the east, counted.)"""
    hit = False
    x0, y0 = ring[-1]
    for x1, y1 in ring:
        if (y0 > lat) != (y1 > lat) and lon < (x1 - x0) * (lat - y0) / (y1 - y0) + x0:
            hit = not hit
        x0, y0 = x1, y1
    return hit


def sphere(lon: float, lat: float) -> tuple[float, float, float]:
    return (math.cos(lat * RAD) * math.sin(lon * RAD), math.sin(lat * RAD), math.cos(lat * RAD) * math.cos(lon * RAD))


# Which bit of a Braille character each of its 2 x 4 dots is.
DOT_BIT = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))
# Line characters by the sides of the cell a line leaves through: north 1, east 2, south 4, west 8.
LINE_CHAR = " ╵╶╰╷│╭├╴╯─┴╮┤┬┼"
NORTH, EAST, SOUTH, WEST = 1, 2, 4, 8


class Globe:
    """The Earth drawn with lines: its outline, coasts and borders. Three ways to show them:
    a picture with smooth lines (terminals that can show pictures), line characters, or Braille dots."""

    def __init__(self):
        self.lon, self.lat, self.zoom = 38.0, 22.0, 1.0
        self.coasts, self.borders = load_coast()
        self.cell = (1.0, 2.0)   # width and height of one character; in pixels when the terminal tells them

    def radius(self, cols: int, rows: int) -> float:
        """In the unit of `cell`. With the default cell a character is twice as tall as wide."""
        return self.zoom * 0.47 * min(cols * self.cell[0], rows * self.cell[1])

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
        return cols / 2 + x1 * radius / self.cell[0], rows / 2 - (y * cos_lat - z1 * sin_lat) * radius / self.cell[1]

    def place(self, col: int, row: int, cols: int, rows: int) -> tuple[float, float] | None:
        """Longitude and latitude under the middle of a character, or None outside the globe: `project` the other way round."""
        radius = self.radius(cols, rows)
        across = (col + 0.5 - cols / 2) * self.cell[0] / radius
        up = -(row + 0.5 - rows / 2) * self.cell[1] / radius
        depth = 1 - across * across - up * up
        if depth <= 0.0025:                      # the same edge as in project()
            return None
        depth = math.sqrt(depth)
        sin_lon, cos_lon, sin_lat, cos_lat = self._turn()
        y = up * cos_lat + depth * sin_lat
        z1 = -up * sin_lat + depth * cos_lat
        x = across * cos_lon + z1 * sin_lon
        z = -across * sin_lon + z1 * cos_lon
        return math.atan2(x, z) / RAD, math.asin(max(-1.0, min(1.0, y))) / RAD

    def paths(self, cols: int, rows: int, borders: bool = True) -> list[tuple[int, list[tuple[float, float]]]]:
        """Everything to draw, as (kind, line of points) in the unit of `cell` (x to the right, y
        down, from the top left corner of the area). Kind 0 is the edge of the globe, 1 a coast,
        2 a border between countries; only what is on the near side."""
        radius = self.radius(cols, rows)
        cx, cy = cols * self.cell[0] / 2, rows * self.cell[1] / 2
        sin_lon, cos_lon, sin_lat, cos_lat = self._turn()
        steps = max(48, int(radius * 1.6))
        found = [(0, [(cx + radius * math.cos(2 * math.pi * n / steps), cy + radius * math.sin(2 * math.pi * n / steps)) for n in range(steps + 1)])]
        for kind, lines in ((1, self.coasts), (2, self.borders if borders else [])):
            for points in lines:
                run: list[tuple[float, float]] = []
                for x, y, z in points:
                    x1 = x * cos_lon - z * sin_lon
                    z1 = x * sin_lon + z * cos_lon
                    if y * sin_lat + z1 * cos_lat <= 0:   # behind the edge: the line stops here
                        if len(run) > 1:
                            found.append((kind, run))
                        run = []
                        continue
                    run.append((cx + x1 * radius, cy - (y * cos_lat - z1 * sin_lat) * radius))
                if len(run) > 1:
                    found.append((kind, run))
        return found

    def render(self, cols: int, rows: int) -> list[str]:
        """Rows of Braille characters, `cols` wide."""
        width, height = cols * 2, rows * 4
        dots = bytearray(width * height)
        to_x, to_y = 2 / self.cell[0], 4 / self.cell[1]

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

        for _kind, path in self.paths(cols, rows):
            before = None
            for x, y in path:
                here = (int(x * to_x), int(y * to_y))
                if before is not None and (before[0] >= 0 or here[0] >= 0) and (before[0] < width or here[0] < width) and \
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

    def render_lines(self, cols: int, rows: int) -> list[str]:
        """Rows of line characters (─ │ ╭ ╮ ╰ ╯ …), `cols` wide: every character shows through
        which of its sides the lines pass, so neighbouring characters join into unbroken strokes."""
        sides = bytearray(cols * rows)
        to_x, to_y = 1 / self.cell[0], 1 / self.cell[1]

        def leave(col: int, row: int, side: int) -> None:
            if 0 <= col < cols and 0 <= row < rows:
                sides[row * cols + col] |= side

        def cross(x0: float, y0: float, x1: float, y1: float, depth: int = 0) -> None:
            """Marks the sides crossed on the way from one point to the next."""
            c0, r0, c1, r1 = math.floor(x0), math.floor(y0), math.floor(x1), math.floor(y1)
            if c0 == c1 and r0 == r1:
                return
            if abs(c1 - c0) + abs(r1 - r0) > 1 and depth < 12:   # more than one side at once: halve the step
                xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
                cross(x0, y0, xm, ym, depth + 1)
                cross(xm, ym, x1, y1, depth + 1)
                return
            if c1 != c0:
                step = 1 if c1 > c0 else -1
                leave(c0, r0, EAST if step > 0 else WEST)
                leave(c0 + step, r0, WEST if step > 0 else EAST)
                c0 += step
            if r1 != r0:
                step = 1 if r1 > r0 else -1
                leave(c0, r0, SOUTH if step > 0 else NORTH)
                leave(c0, r0 + step, NORTH if step > 0 else SOUTH)

        # Borders only when zoomed in: at the size of the whole globe they would fill it with junctions.
        for _kind, path in self.paths(cols, rows, borders=self.radius(cols, rows) / self.cell[0] >= 70):
            before = None
            for x, y in path:
                here = (x * to_x, y * to_y)
                if before is not None and (before[0] >= 0 or here[0] >= 0) and (before[0] < cols or here[0] < cols) and \
                        (before[1] >= 0 or here[1] >= 0) and (before[1] < rows or here[1] < rows):
                    cross(before[0], before[1], here[0], here[1])
                before = here
        return ["".join(LINE_CHAR[sides[row * cols + col]] for col in range(cols)) for row in range(rows)]

    def picture(self, cols: int, rows: int, scale: float = 1.0) -> tuple[int, int, bytearray]:
        """The same lines as a picture: width, height and one byte per pixel (how much of the pixel
        a line covers). `cell` must hold the size of a character in pixels; `scale` shrinks the picture."""
        width, height = max(1, int(cols * self.cell[0] * scale)), max(1, int(rows * self.cell[1] * scale))
        cover = bytearray(width * height)
        fine = max(1.0, min(self.cell[0] * scale / 9.0, 2.5))   # thicker lines where a character has many pixels
        large = self.radius(cols, rows) * scale > 220   # on a small globe the map's points are already closer than a pixel
        for kind, path in self.paths(cols, rows):
            points = [(x * scale, y * scale) for x, y in path]
            if kind and large:               # coasts and borders: round off the corners of the coarse map data
                points = smooth(points)
            thick, most = ((1.7, 255), (1.3, 255), (1.0, 120))[kind]   # borders are thinner and fainter than coasts
            before = points[0]
            last = len(points) - 1
            for place, here in enumerate(points):
                # A step shorter than a pixel adds nothing: wait for the next point (the last one is always drawn).
                if place and (place == last or abs(here[0] - before[0]) + abs(here[1] - before[1]) >= 1.0):
                    stroke(cover, width, height, before[0], before[1], here[0], here[1], thick * fine, most)
                    before = here
        return width, height, cover


def smooth(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Cuts every corner of a line once (Chaikin), which turns a chain of straight pieces into a curve."""
    if len(points) < 3:
        return points
    out = [points[0]]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        out.append((x0 * 0.75 + x1 * 0.25, y0 * 0.75 + y1 * 0.25))
        out.append((x0 * 0.25 + x1 * 0.75, y0 * 0.25 + y1 * 0.75))
    out.append(points[-1])
    return out


def stroke(cover: bytearray, width: int, height: int, x0: float, y0: float, x1: float, y1: float, thick: float, most: int = 255) -> None:
    """Draws one straight piece with soft edges: every pixel gets the share of it the line covers
    (`most` where it is fully covered)."""
    dx, dy = x1 - x0, y1 - y0
    half = thick / 2
    if abs(dx) >= abs(dy):
        if x0 > x1:
            x0, y0, x1, y1 = x1, y1, x0, y0
        slope = dy / dx if dx else 0.0
        reach = half * math.sqrt(1 + slope * slope)   # the line's height where a column cuts it
        first, last = max(0, int(x0)), min(width - 1, math.ceil(x1) - 1)
        y = y0 + slope * (first + 0.5 - x0)
        for px in range(first, last + 1):
            low = int(y - reach - 0.5)
            for py in range(max(0, low), min(height - 1, low + int(reach * 2) + 2) + 1):
                share = reach + 0.5 - abs(py + 0.5 - y)
                if share > 0:
                    value = most if share >= 1 else int(share * most)
                    at = py * width + px
                    if value > cover[at]:
                        cover[at] = value
            y += slope
    else:
        if y0 > y1:
            x0, y0, x1, y1 = x1, y1, x0, y0
        slope = dx / dy
        reach = half * math.sqrt(1 + slope * slope)
        first, last = max(0, int(y0)), min(height - 1, math.ceil(y1) - 1)
        x = x0 + slope * (first + 0.5 - y0)
        for py in range(first, last + 1):
            low = int(x - reach - 0.5)
            base = py * width
            for px in range(max(0, low), min(width - 1, low + int(reach * 2) + 2) + 1):
                share = reach + 0.5 - abs(px + 0.5 - x)
                if share > 0:
                    value = most if share >= 1 else int(share * most)
                    if value > cover[base + px]:
                        cover[base + px] = value
            x += slope


PICTURE_ID = 7717   # the number this program gives its one picture in the terminal


def picture_commands(x: int, y: int, cols: int, rows: int, width: int, height: int, cover: bytearray) -> str:
    """What to write to a terminal that speaks the Kitty graphics protocol (Kitty, Ghostty, …) to
    show the picture at a character position, stretched over cols x rows characters and under
    the text. White where a line is, see-through elsewhere. An earlier picture is replaced."""
    pixels = bytearray(b"\xff\xff\xff\x00" * (width * height))
    pixels[3::4] = cover
    data = base64.b64encode(zlib.compress(bytes(pixels), 1)).decode("ascii")
    head = f"a=T,f=32,o=z,i={PICTURE_ID},p=1,s={width},v={height},c={cols},r={rows},z=-1,C=1,q=2"
    parts = [f"\x1b[{y + 1};{x + 1}H"]
    for start in range(0, len(data), 4096):
        more = 1 if start + 4096 < len(data) else 0
        parts.append(f"\x1b_G{head + ',' if start == 0 else ''}m={more};{data[start:start + 4096]}\x1b\\")
    return "".join(parts)


PICTURE_OFF = f"\x1b_Ga=d,d=I,i={PICTURE_ID},q=2\x1b\\"

# Renbode's mark (a runner carrying the globe), 96 x 96 pixels, see-through around the drawing:
# made from web/public/icons/icon.svg without its background. Shown beside the name where the
# terminal can show pictures.
ICON_ID = 7718
ICON_SIDE = 96
ICON_COLS, ICON_ROWS = 2, 1   # two characters side by side are about a square
ICON = (
    "eNrtXAuQHFUV7YTd2d1sSORTEREUARELKiWSmPArEFGxoPhYZQIxUpSxEi0+lqDRUgtDAUoBfigDBVoaPvJb/FTMzmcJZiGVZAFjkt3uno0kfGJKiwSy"
    "EZLdmenu2fbcnu6Znt5+PT2/le25t+pVJq+73+ycd9+99517X0sSCwsLCwsLCwsLCwsLCwsLCwsLi5RSj57x3M7jpZ6eIxiMJssqc3pnUr6oPaH8MhZX"
    "hmMJJYNm2i2P9u9YUn4mllSulRK7ZjFgjZOOhPwF4LvdhXeldqAjod6Keehg9OqQni1dwPIJD7bvQMeTWAM5d397Qh3Av+nye9Wdsb6h0xnI6mVm3+Ac"
    "YPyyC883YF+WxjaoZ+DzQbvvkBtz6PyN7an0p/E55XruYGcqfQkjWoXAbkB3t5QwlH8v9b/RWegv2qFMW2LoQql36CjcO2T3Zdvj6qdoiFhcXYL+seI8"
    "JeW5rQShaZrtWV3/Yk7Pr0T7US5nXIW+GWGeJbyL2MflVaV+ZWXR3iTlZU5/V598IvpG7Gsv4cunUT/mYoG9Rqz1Q/FSK2Cf0fXPZTXjNTTT0/ZncsZX"
    "g55tT6QXAqtxC7Ok+ljxQr8604Vx34TnkuqKoh1KqleU5ix9lR0fYc6Un0cd+6xhfAk46z7Yu1r+RnGso2yycfyP1DfY7Ydve+/Q2RMe7O9vw7Vd9j2p"
    "svUUV9Y49qkzOXxShG3OTOD7VjD2VtOyWfPUCXYHNrqIcVz+Zvm6UPptXzAgtluOfVINad0/j/XYJ2e/cHtk7Y5mfCME9oWW0++ZiJ96m43fmFv36TP6"
    "nXhzpXDtpNRTXT57sWfsP9vXBiNrezTjt6Hx14yNE/CLKxttjNaV23ZlvoNrW3LonGDfjX1w4d67Pf7hemeM7rXyByOq/0+Exz+/zQe7PZb/jCurO3uH"
    "TnZaR1K+2W373de8jeIf+95E2Rjx4ctLsZMyP5L45/Q7Q+OvG896nMc08o9VcAy1t7h6ZRTx1zTtLGA7HgZ/7Aeu8fJrwEabFPyT8pej6gNymvFoRew1"
    "Ywtipek+9mevHfc/TpyB0+A773Jhd7X7mrfhnm22DdtYdq1veHmJK0ovjHAMOiObM+IBdv8fo6b5IcG+d8DGqMw2tfXK57ri0nkV/O+bBYzl+zxjL3bG"
    "6EoMnhBx7mE69rlLgXc/2n/RRuGbXwb2N+OakBOGbv/U4WssvseR9VtnU0xvc2w3iZ4nXEs6rlzn2YM9aV/bxQSbgHso8DW2nUEexWdtANfnhfF/XLnB"
    "fn7cyos58vzwMeh7195b3MtIS8IcF3CWbQx3Sz1qrISteouDLWLJ03wW3TTo+I7CGlE2lc+r8gtnXxxLqWcw0GLpSMmXueLEezw6PGrj+PQE2xWXF7l8"
    "9NKi70iq55f2zuCxWSrzz3G1t2TH5a+7OIS7fGN4cD3E19nX0sTF2XnLU2Cv9tlr4u2udTs+HBH/Ohux/tmI4Rdb3L5mrIGP3VTgnPPb4GuXSfXlX2YB"
    "M8WxNxaXANskrd15JHB/3e4fifWmzyQ/jf3sBicPTzl6R+8d7Glf0dmrfHaKYXwkMJ5H+yRg/GNg/AjaZmC8L8z+CnPwJMbort0OWVzaay4+baAtpV5A"
    "/I+zTwa+b0HHX3Tle+8kvwtd/40TL5HtQcz6tSmE+9HgBv4CDI0quDRRrC+DZz6t5j8GdgXx5gue/esg7Q+Ab76cU7B4n5SLJ6VYdT/N2VTi76G3f68f"
    "97L2LtbQ1bWbIrPjmu17V32gL72/Co5Bwxp4eCrxnFa+NmekGoy908bB99+N7whdpzamaQvx3Gq0t2mMkYxm/u7NA7lPbHiVaiIO+2Cet7jPpPqDzr7B"
    "j00xWz8Ntv3xJmHvbn87ZJpzhPmDrHkKfM1tWU1/NWCM0d2HzDndcfU41Pyc1ZZQzrNyilO41gq6ee8kYO/wzntJt8v8jZb/lh0/heJOkWO+XIpMzir/"
    "nQq/dwz37ABufyQbQjlG1DdcjP5/1TEPOStXUPDzuWqfR1z2mUhwxTnjWvyefMBv3eeXJ8dziwLizj/AhvywMfGTb3vRtOt7prTe6/olFXTvPdpj+XGb"
    "WA+K4BnDiTcx/ucd39mgdhB+4X58/6ypr/e5uTYvLK4PQe2aYM0sDsirPFoWw4yZJ6BvoA7MaQ2tx5q6Lmzt3Pte7xFjVKjRGRfVqIXVfc8zHbj2UDW4"
    "U34M33PDe6Z5TMTyIog1jF3B8Un+1gB/sSgAs8ek4NqI6wu+XPjdu+GTV2EOPy5Ftj5H/1Ww7un3BeW0qtV9yTc/r6suX30A/z44puvnRsGnSpXrc14J"
    "iluCMKhH9z3zeATi/wXA/Bx8jrUSr454+08CDJ8LwqIRus9icSoLgFfWo/evENdcYZ/QEN1nsWzwPGD+DMUY8Hd3VMKedf//vkcOHe+zNL6OJ0D3yXY9"
    "TTEj+Ibv476b0JZjvpagfQX7t0tpj431Np/20VgnJ2cy5kkYs4uRDa37i5rA3+iYt6eiwCM0Wfdp37q7WTw0xbuMcoDuWzalqbkAPagWsZXlsGkeR/xn"
    "k/EfB/6djLZvDfmaSciFvc5I++4P5gfkZMDBGw9buWLd6LHrzNfj/y8h9tlqc3t07nekAr9Neci1jLZvHn5zQD3Pt2vIbw76+l/kHxlx7/ktq2ZfxI2m"
    "qUal6poWQY6NYltG3HNuRTP2iO2FfmkNebYzxee/zE8y6mVnF+8IsNV/rXH/tkQwZhbz3caoS06e9kSqaxLVitTKsWFOfybwI9sZ9bK8wLPVvCcgfF2X"
    "0cucdcV3xZwfUHe2j2r9pdrfR7BHkGP+HiNf5De3BnA0y+o5oyGc1xp8eTTz8fnlQed0/c5Ih/YpyKmLxqa6oBbX+3aqaYIdfkdYAwS7VOfcrhCMPdLC"
    "uHfTHjYwzi/Ynaca8C6aX4vqN1sNd9SRHYtY8PYAfS+rr0ee6iMNwP8FwfirWya2yZgfpZpV/ObDoWv/9PxPGlRrdEDgV1ZIkc8b5uZSfqnye/AmcDzD"
    "jahzHR01jxf6Xl0/L8Kx/IXY8yRCnyNx1ZHQu6so7yI1qMYlIOcyW4pYDE/nC2us86Z62AeoNqHBf9NR3jqvKPIO2axxBdmMGnAfIb4t6Cxc/ZxG/rue"
    "78zQuaUI1YZcWbWdwdk34HILnfOdJHt4MdVcEw8Hvvn0iL3rcWMVflWl+vtWqzduci3/cIhzJJvJRtXDI7AI9f8B8VlzYx3W/gWMUnPPEhXqDkpn5ohX"
    "p5wfozOJ77nT9Yso/qQ9DyPCwsLCwsLCwsLCwsLCwsLCwsLC8n6X/wEwUv0F"
)
ICON_OFF = f"\x1b_Ga=d,d=I,i={ICON_ID},q=2\x1b\\"


def icon_pixels(width: int, height: int) -> bytes:
    """The mark as width x height pixels (red, green, blue, cover), as large as fits and in the
    middle, averaged down from the kept picture so that it stays clean at the size of a letter."""
    source = zlib.decompress(base64.b64decode(ICON))
    side = max(1, min(width, height, ICON_SIDE))
    left, top = (width - side) // 2, (height - side) // 2
    out = bytearray(width * height * 4)
    for py in range(side):
        y0 = py * ICON_SIDE // side
        y1 = max(y0 + 1, (py + 1) * ICON_SIDE // side)
        for px in range(side):
            x0 = px * ICON_SIDE // side
            x1 = max(x0 + 1, (px + 1) * ICON_SIDE // side)
            red = green = blue = cover = 0
            for sy in range(y0, y1):
                at = (sy * ICON_SIDE + x0) * 4
                for _ in range(x0, x1):
                    a = source[at + 3]
                    red += source[at] * a
                    green += source[at + 1] * a
                    blue += source[at + 2] * a
                    cover += a
                    at += 4
            if cover:
                place = ((top + py) * width + left + px) * 4
                out[place:place + 4] = bytes((red // cover, green // cover, blue // cover, cover // ((y1 - y0) * (x1 - x0))))
    return bytes(out)


def icon_commands(x: int, y: int, cell: tuple[float, float]) -> str:
    """What to write to show the mark at a character position, two characters wide and one high."""
    width, height = max(2, round(cell[0] * ICON_COLS)), max(2, round(cell[1] * ICON_ROWS))
    data = base64.b64encode(zlib.compress(icon_pixels(width, height), 1)).decode("ascii")
    head = f"a=T,f=32,o=z,i={ICON_ID},p=1,s={width},v={height},c={ICON_COLS},r={ICON_ROWS},z=-1,C=1,q=2"
    parts = [f"\x1b[{y + 1};{x + 1}H"]
    for start in range(0, len(data), 4096):
        more = 1 if start + 4096 < len(data) else 0
        parts.append(f"\x1b_G{head + ',' if start == 0 else ''}m={more};{data[start:start + 4096]}\x1b\\")
    return "".join(parts)


def cell_pixels(out) -> tuple[float, float] | None:
    """The size of one character in pixels, when the terminal tells the size of its window."""
    try:
        import fcntl
        import termios
        rows, cols, x_pixels, y_pixels = struct.unpack("HHHH", fcntl.ioctl(out.fileno(), termios.TIOCGWINSZ, b"\0" * 8))
    except (ImportError, OSError, ValueError, AttributeError, struct.error):
        return None
    if not (rows and cols and x_pixels and y_pixels):
        return None
    return x_pixels / cols, y_pixels / rows


def picture_cell(fd: int, out, wait: float = 0.5) -> tuple[float, float] | None:
    """The size of one character in pixels when this terminal can show pictures, else None.
    Asks the terminal (a picture question, then a question every terminal answers) and waits
    for the answers; the terminal must not echo and must hand over single keys."""
    cell = cell_pixels(out)
    if cell is None:
        return None
    out.write("\x1b_Gi=31,s=1,v=1,a=q,t=d,f=24;AAAA\x1b\\\x1b[c")
    out.flush()
    answer = b""
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline and not re.search(rb"\x1b\[\?[0-9;]*c", answer):
        ready, _, _ = select.select([fd], [], [], max(0.0, deadline - time.monotonic()))
        if not ready:
            break
        answer += os.read(fd, 256)
    return cell if b"_Gi=31;OK" in answer else None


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
            **(lambda doc: {"conflicts": doc.get("conflicts", []), "shapes": doc.get("shapes") or {}})(self.json("data/conflicts.json", {"conflicts": []})),
            "aircraft": self.json("data/aircraft.json", {}) or None,
            "listen": self.json("data/listen.json", {}),
            "advisories": self.json("data/advisories.json", {}) or None,
            "markets": self.json("data/markets.json", {}) or None,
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
        self.welcomed = False           # the greeting is said once a session
        self._outlines: dict[str, tuple[list, tuple[float, float, float, float]]] = {}
        self.voice_kind = str(config.get("voice_kind") or "auto")   # auto, a server voice's id, or device
        self.no_sound_until = 0.0       # until then the Voice row says that the selected item has no reading yet
        self.globe_want = str(config.get("globe") or "auto")   # auto, picture, lines or dots
        self.picture_cell: tuple[float, float] | None = None    # a character's size in pixels, when the terminal shows pictures
        self.picture: tuple[int, int, int, int] | None = None   # where this frame wants the globe's picture (x, y, columns, rows)
        self.icon: tuple[int, int] | None = None                # where this frame wants the mark (x, y)
        self.mode = 1                   # 0 briefing, 1 reports, 2 conflicts, 3 warning signs, 4 markets
        self.pick = [0] * 5             # selected row of each list
        self.query = ""                 # what the reports list is searched for ("/")
        self.typing = False             # keys go into the search until Enter or Esc
        self.list_top = [0] * 5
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
        text = None if self.lang == item.get("lang", "en") else (item.get("titles") or {}).get(self.lang)
        shown, translated = (text, True) if text else (item.get("title", ""), False)
        if item.get("unverified"):  # only reporters' or analysts' accounts say it: marked wherever it is shown
            shown = f"[{self.t('unverified')}] {shown}"
        return shown, translated

    def country(self, code: str) -> str:
        names = ((self.data or {}).get("stories", {}).get("countries", {}).get(code) or {}).get("names", {})
        return names.get(self.lang) or names.get("en") or code

    def remember(self) -> None:
        self.config.update({"lang": self.lang, "voice": self.voice.on, "planes": self.show_planes, "rotate": self.rotate,
                            "voice_kind": self.voice_kind, "globe": self.globe_want})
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
            own = story.get("lang", "en")
            lang = self.lang if self.lang == own or (story.get("titles") or {}).get(self.lang) else own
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

    def tab_summary(self) -> str:
        """One sentence on what the screen just chosen shows; said aloud when sound is on."""
        data = self.data or {}
        if self.mode == 1:
            stories = self.all_stories()
            return self.t("sumReports").format(n=len(stories), u=sum(1 for s in stories if s.get("priority") == "high"))
        if self.mode == 2:
            conflicts = self.conflicts()
            text = self.t("sumConflicts").format(n=len(conflicts))
            top = max(conflicts, key=lambda c: (c.get("intensity") or {}).get("score") or 0, default=None)
            level = int(((top or {}).get("intensity") or {}).get("level") or 0)
            if top and level > 0:
                names = top.get("names") or {}
                text += " " + self.t("sumConflictsTop").format(name=names.get(self.lang) or names.get("en", ""), word=self.t(f"lvl{level}"))
            return text
        if self.mode == 3:
            return self.t("sumSigns").format(n=len(self.signs()), e=len((data.get("advisories") or {}).get("events") or []))
        if self.mode == 4:
            rows = {item.get("id"): item for _, item in self.market_rows()}
            said = [rows[ident] for ident in ("SP500", "RBRTE", "VIXCLS") if ident in rows and rows[ident].get("change") is not None]
            return self.t("markets") + ". " + ". ".join(f"{item.get('name', '')} {item['change']:+.1f}%" for item in said) + ("." if said else "")
        return self.t("briefing")

    def say_tab(self) -> None:
        if self.voice.on and self.data is not None:
            self.voice.say(self.tab_summary(), self.lang)

    def welcome(self) -> bool:
        """The greeting, once a session and only with sound on: in the chosen server voice when
        the server has made it, in the computer's own voice when that is the chosen one. False
        when nothing was said (a server voice is chosen and the server has no greeting yet)."""
        if self.welcomed or not self.voice.on:
            return False
        words = (self.t("welcome"), self.lang)
        offered = self.offered()
        if self.voice_kind != "device" and offered and self.voice.players and self.link.source is not None:
            greetings = {v.get("id"): (v.get("welcome") or {}).get(self.lang) for v in (self.data or {}).get("voices") or [] if isinstance(v, dict)}
            wanted = self.voice_kind if self.voice_kind in offered else offered[0]
            sound = next((path for path in (greetings.get(voice) for voice in [wanted] + offered) if isinstance(path, str) and self.voice.can_play(path)), None)
            if not sound:
                return False
            self.welcomed = True
            self.voice.play(self.link.source, sound, [words])
            return True
        self.welcomed = True
        self.voice.say(*words)
        return True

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
            label = self.t("notice" if alert.get("kind") else "breaking")   # a notice is not breaking news
            if translated or self.lang == alert.get("lang", "en"):
                tail = f" {self.t('outlets').format(n=alert['outlets'])}" if (alert.get("outlets") or 0) >= 2 else ""
                words = [(f"{label}. {text}.{tail}", self.lang)]
            else:
                words = [(label + ".", self.lang), (alert["title"], alert.get("lang", "en"))]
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
            self.welcome()
            self.handle_news(data)
        return True

    def poll(self) -> None:
        """Background thread: reach the server, then read its files every half minute."""
        while True:
            ok = self.load_once()
            self.fresh.set()
            time.sleep(REFRESH_SECONDS if ok else 8)

    # -- what is selected --
    def all_stories(self) -> list[dict]:
        return (self.data or {}).get("stories", {}).get("stories", [])

    def stories(self) -> list[dict]:
        """The reports list: every story, or while a search is typed those whose headline (original
        or in the chosen language) or outlets contain it."""
        found = self.all_stories()
        words = self.query.strip().lower()
        if not words:
            return found
        return [s for s in found if words in " ".join([s.get("title", ""), (s.get("titles") or {}).get(self.lang, "")]
                                                      + [o.get("name", "") for o in s.get("sources", [])]).lower()]

    def conflicts(self) -> list[dict]:
        return (self.data or {}).get("conflicts", [])

    def levels(self) -> dict[str, int]:
        """Country code to the intensity level (1-4) of the strongest listed conflict that takes place there."""
        out: dict[str, int] = {}
        for conflict in self.conflicts():
            level = int((conflict.get("intensity") or {}).get("level") or 0)
            if level > 0:
                for code in conflict.get("areas") or conflict.get("countries") or []:
                    out[code] = max(out.get(code, 0), level)
        return out

    def outline(self, code: str) -> tuple[tuple[float, float, float, float], list]:
        """A country's outline from the server with the box around it (west, south, east, north); no rings when the server sent none."""
        rings = ((self.data or {}).get("shapes") or {}).get(code) or []
        known = self._outlines.get(code)
        if known and known[0] is rings:
            return known[1], rings
        points = [point for ring in rings for point in ring]
        bounds = (min(p[0] for p in points), min(p[1] for p in points), max(p[0] for p in points), max(p[1] for p in points)) if points else (0.0, 0.0, 0.0, 0.0)
        self._outlines[code] = (rings, bounds)
        return bounds, rings

    def signs(self) -> list[dict]:
        """Countries some government warns about, strongest first (the server's order)."""
        return ((self.data or {}).get("advisories") or {}).get("countries") or []

    def market_rows(self) -> list[tuple[str, dict]]:
        """Every market figure with the group it belongs to, in the server's order."""
        groups = ((self.data or {}).get("markets") or {}).get("groups") or []
        return [(group.get("id", ""), item) for group in groups for item in group.get("items", [])]

    def sign_link(self) -> str:
        """The page of the government that warns most strongly about the selected country."""
        rows = self.signs()
        if not rows:
            return ""
        levels = rows[min(self.pick[3], len(rows) - 1)].get("levels") or {}
        best = max(levels.values(), key=lambda level: (level.get("level", 0), len(level.get("flags") or [])), default={})
        return best.get("url") or ""

    def selected_codes(self) -> list[str]:
        if self.mode == 3 and self.signs():
            return [self.signs()[min(self.pick[3], len(self.signs()) - 1)].get("code", "")]
        if self.mode == 2 and self.conflicts():
            return self.conflicts()[min(self.pick[2], len(self.conflicts()) - 1)].get("countries", [])
        if self.stories():
            return self.stories()[min(self.pick[1], len(self.stories()) - 1)].get("countries", [])
        return []

    def brand(self, screen: Screen, x: int, y: int, width: int, height: int) -> None:
        """The frame that carries the name, with the mark to the left of the name where the
        terminal can show pictures."""
        if self.picture_cell and width >= 24:
            screen.frame(x, y, width, height, " " * (ICON_COLS + 1) + ("RENBODE · made by VertigoJang" if width >= 48 else "RENBODE"))
            self.icon = (x + 3, y)
        else:
            screen.frame(x, y, width, height, "RENBODE · made by VertigoJang" if width >= 44 else "RENBODE")

    # -- drawing: the globe --
    def globe_kind(self) -> str:
        """How the globe is drawn now: as a picture where the terminal can show one, else with line
        characters; Braille dots only when asked for."""
        if self.globe_want in ("lines", "dots"):
            return self.globe_want
        return "picture" if self.picture_cell else "lines"

    def draw_globe(self, screen: Screen, x0: int, y0: int, cols: int, rows: int, now: float, labels: bool) -> None:
        if cols < 4 or rows < 2:
            return
        kind = self.globe_kind()
        if kind == "picture":
            # The lines are a picture under the text; the characters of the area stay empty except for marks and names.
            self.globe.cell = self.picture_cell or (1.0, 2.0)
            self.picture = (x0, y0, cols, rows)
        else:
            self.globe.cell = (1.0, 2.0)
            for row, text in enumerate(self.globe.render_lines(cols, rows) if kind == "lines" else self.globe.render(cols, rows)):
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
                        angle = math.degrees(math.atan2(ahead[0] - here[0], -(ahead[1] - here[1]) * self.globe.cell[1] / self.globe.cell[0])) % 360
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
        # Hatching around a country says how intense the conflict there is: the wider and denser, the higher the level.
        # The hatching lies exactly inside the country's outline (sent by the server), so it never reaches a neighbour.
        levels = self.levels()
        outlines = [(level, bounds, rings) for code, level in levels.items() for bounds, rings in [self.outline(code)] if rings]
        if outlines:
            for row in range(rows):
                for col in range(cols):
                    spot = self.globe.place(col, row, cols, rows)
                    if not spot:
                        continue
                    lon, lat = spot
                    level = max((lv for lv, (west, south, east, north), rings in outlines
                                 if west <= lon <= east and south <= lat <= north and any(inside(lon, lat, ring) for ring in rings)), default=0)
                    # Denser with every level: every third character, every second, every one, then crossed.
                    if level and (level >= 3 or (col + (2 if level == 1 else 1) * row) % (3 if level == 1 else 2) == 0):
                        screen.put(x0 + col, y0 + row, "╳" if level == 4 else "╱", BOLD if level >= 3 else NORMAL)
        for code, level in levels.items():
            place = data["stories"].get("countries", {}).get(code)
            here = self.globe.project(place["lon"], place["lat"], cols, rows) if place else None
            if not here or not (0 <= int(here[0]) < cols and 0 <= int(here[1]) < rows):
                continue
            col, row = int(here[0]), int(here[1])
            if not any(c == col and r == row for c, r, *_ in dots):
                screen.put(x0 + col, y0 + row, "●", BOLD)      # a listed conflict without a story in the list still has its place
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
        names = {s["id"]: s for s in self.all_stories()}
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
            field(self.t("support"), f"{score:3d} [{'#' * round(score / 10)}{'-' * (10 - round(score / 10))}]"
                  + (f"  {self.t('unverified')}" if story.get("unverified") else ""))
            field(self.t("sources"), ", ".join(s["name"] for s in story.get("sources", [])) or "–")
            field(self.t("reports"), str(story.get("report_count", 1)))
            reports = story.get("reports") or []
            if len(reports) > 1:
                lines += [("", NORMAL), (self.t("all"), BOLD)]
                for report in reports:
                    parts = wrap(f"{report['title']} ({report['source']}, {self.ago(report.get('published', ''))})", width - 2)
                    lines += [(("· " if n == 0 else "  ") + part, DIM) for n, part in enumerate(parts)]
            return self.t("detail"), lines
        if self.mode == 3:
            signs = self.signs()
            if not signs:
                return self.t("detail"), [(self.t("none"), DIM)]
            country = signs[min(self.pick[3], len(signs) - 1)]
            advisories = self.data.get("advisories") or {}
            governments = advisories.get("governments") or {}

            def government(gov: str) -> str:
                names = (governments.get(gov) or {}).get("names") or {}
                return names.get(self.lang) or names.get("en") or gov.upper()
            lines += [(part, BOLD) for part in wrap((country.get("names") or {}).get(self.lang) or (country.get("names") or {}).get("en", ""), width)]
            lines.append(("", NORMAL))
            levels = country.get("levels") or {}
            label = max([text_width(government(gov)) for gov in levels] + [4])
            for gov in GOVERNMENTS:
                level = levels.get(gov)
                if not level:
                    continue
                steps = ", ".join(self.t(FLAG_KEYS[flag]) for flag in level.get("flags") or [] if flag in FLAG_KEYS)
                grade = int(level.get("level", 0))
                field(government(gov), f"{grade}/3 [{'#' * grade}{'-' * (3 - grade)}]" + (f" ({self.t('partial')})" if level.get("partial") else "")
                      + (f"  {self.ago(level['updated'])}" if level.get("updated") else ""))
                if steps:
                    lines += [(" " * (label + 3) + part, BOLD) for part in wrap("! " + steps, max(8, width - label - 3))]
            changes = [event for event in advisories.get("events") or [] if event.get("code") == country.get("code")]
            for event in changes[:8]:
                what = self.t(FLAG_KEYS[event["flag"]]) if event.get("kind") == "flag" and event.get("flag") in FLAG_KEYS else f"{event.get('from', '?')} → {event.get('to', '?')}"
                lines += [("", NORMAL)] if event is changes[0] else []
                lines += [(part, DIM) for part in wrap(f"· {self.ago(event.get('time', ''))}  {government(event.get('gov', ''))}: {what}", width)]
            lines.append(("", NORMAL))
            lines += [(part, DIM) for part in wrap(self.t("signs_note"), width)]
            return self.t("detail"), lines
        if self.mode == 4:
            rows = self.market_rows()
            if not rows:
                return self.t("detail"), [(self.t("none"), DIM)]
            group, item = rows[min(self.pick[4], len(rows) - 1)]
            markets = self.data.get("markets") or {}
            source = (markets.get("sources") or {}).get(item.get("source", "")) or {}
            change = item.get("change")
            lines += [(part, BOLD) for part in wrap(item.get("name", ""), width)]
            lines.append((self.t("g_" + group) if "g_" + group in TEXT["en"] else group, DIM))
            lines.append(("", NORMAL))
            lines.append((f"{item.get('value', 0):,.{int(item.get('digits', 2))}f} {item.get('unit', '')}".rstrip(), BOLD))
            lines.append((("" if change is None else f"{change:+.2f}%   ") + str(item.get("date", "")), NORMAL))
            series = [v for v in item.get("series") or [] if isinstance(v, (int, float))][-max(2, min(width, 30)):]
            if len(series) >= 2:
                low, span = min(series), (max(series) - min(series)) or 1
                lines.append(("".join("▁▂▃▄▅▆▇█"[min(7, int((v - low) / span * 8))] for v in series), NORMAL))
            lines.append(("", NORMAL))
            lines += [(part, DIM) for part in wrap(source.get("name", "") + (" –" if source.get("error") else ""), width)]
            if source.get("notice"):
                lines += [(part, DIM) for part in wrap(source["notice"], width)]
            lines.append(("", NORMAL))
            lines += [(part, DIM) for part in wrap(self.t("markets_note"), width)]
            return self.t("detail"), lines
        conflicts = self.conflicts()
        if not conflicts:
            return self.t("detail"), [(self.t("none"), DIM)]
        conflict = conflicts[min(self.pick[2], len(conflicts) - 1)]
        name = (conflict.get("names") or {}).get(self.lang) or (conflict.get("names") or {}).get("en", "")
        lines += [(part, BOLD) for part in wrap(name + (f" [{self.t('auto')}]" if conflict.get("status") == "auto" else ""), width)]
        lines.append(("", NORMAL))
        label = max(label, text_width(self.t("intensity")))
        field(self.t("place"), ", ".join(self.country(c) for c in conflict.get("countries", [])) or "–")
        field(self.t("reports"), str(conflict.get("report_count") or conflict.get("story_count") or 0))
        measured = conflict.get("intensity") or {}
        if int(measured.get("level") or 0) > 0:
            level, parts = int(measured["level"]), measured.get("factors") or {}
            field(self.t("intensity"), f"{'▮' * level}{'▯' * (4 - level)} {self.t('lvl' + str(level))}  {measured.get('score', 0)}/100")
            lines += [(part, DIM) for part in wrap(" · ".join(f"{self.t(key)} {parts.get(name, 0)}" for key, name in (
                ("ipReports", "reports"), ("ipOutlets", "outlets"), ("ipUrgent", "urgent"), ("ipViolent", "violent"))), width)]
        stories = {s["id"]: s for s in self.all_stories()}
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
        which = self.mode if self.mode in (2, 3, 4) else 1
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
            title = f"{self.t('reports')} ({len(stories)})" + (f"  /{self.query}{'_' if self.typing else ''}" if self.query or self.typing else "")
        elif which == 3:
            for n, country in enumerate(self.signs(), 1):
                levels = country.get("levels") or {}
                # One column per government (US GB DE CA): its level 0-3, "*" when it holds for parts only, "!" for a step about its staff.
                marks = " ".join((f"{levels[gov].get('level', 0)}" + ("!" if levels[gov].get("flags") else "*" if levels[gov].get("partial") else " ")) if gov in levels else "· "
                                 for gov in GOVERNMENTS)
                name = (country.get("names") or {}).get(self.lang) or (country.get("names") or {}).get("en", "")
                tail = f" │ {marks}│ {country.get('score', 0):>3}" if inner_w >= 44 else f" │ {country.get('score', 0):>3}"
                head = f"{n:>2} "
                rows.append(head + pad(name, inner_w - text_width(head) - text_width(tail)) + tail)
            title = f"{self.t('signs')} ({len(rows)})  US GB DE CA" if inner_w >= 44 else f"{self.t('signs')} ({len(rows)})"
        elif which == 4:
            for group, item in self.market_rows():
                change = item.get("change")
                moved = "" if change is None else f"{change:+.2f}%"
                number = f"{item.get('value', 0):,.{int(item.get('digits', 2))}f}"
                tail = f" │ {number:>12} │ {moved:>8} │ {str(item.get('date', ''))[5:]}" if inner_w >= 50 else f" {number:>10} {moved:>8}"
                rows.append(pad(" " + item.get("name", ""), inner_w - text_width(tail)) + tail)
            title = f"{self.t('markets')} ({len(rows)})"
        else:
            conflicts = self.conflicts()
            most = max([1] + [c.get("report_count") or c.get("story_count") or 0 for c in conflicts])
            for n, conflict in enumerate(conflicts, 1):
                count = conflict.get("report_count") or conflict.get("story_count") or 0
                name = (conflict.get("names") or {}).get(self.lang) or (conflict.get("names") or {}).get("en", "")
                if conflict.get("status") == "auto":
                    name += f" [{self.t('auto')}]"
                bar = round(10 * count / most)
                level = int((conflict.get("intensity") or {}).get("level") or 0)
                grade = "▮" * level + "▯" * (4 - level)          # how intense it is, four steps
                tail = f" │ {grade} │ {count:>4} │ {'#' * bar}{'-' * (10 - bar)}" if inner_w >= 56 else f" │ {grade} │ {count:>4}" if inner_w >= 34 else f" │ {count:>4}"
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
        shown = (f"[{self.t('notice')}] " if alert.get("kind") else "") + self.title(alert)[0]   # a notice is marked as one
        screen.put(x + 2, y + 1, clip(shown, width - 6 - text_width(tail)), BOLD)
        screen.put(x + width - 2 - text_width(tail), y + 1, tail, DIM)

    def draw_top(self, screen: Screen, x: int, y: int, width: int, height: int, now: float) -> None:
        """One frame with the globe, the numbers beside it and, where there is room, the briefing."""
        self.brand(screen, x, y, width, height)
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
        self.picture = None
        self.icon = None
        width, height = screen.width, screen.height
        if width < 30 or height < 8:
            screen.put(0, 0, clip(f"Renbode: {self.t(self.state)}", width), BOLD)
            return
        help_row = 1 if height >= 16 else 0
        body = height - help_row
        if help_row:
            screen.put(1, height - 1, clip((self.t("help") + "  / " + self.t("search")).replace("  q ", "  p ▶  q "), width - 2), DIM)
        if self.only == "globe":
            self.brand(screen, 0, 0, width, body)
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
            start = 1
            if self.picture_cell:   # the mark first, then the name
                self.icon = (1, 0)
                start = 1 + ICON_COLS + 1
            x = screen.put(start, 0, "Renbode", BOLD)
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
        if name == "\x03":
            return False
        if self.typing:                       # the search of the reports list takes the keys
            if name in ("enter", "esc"):
                self.typing = False
                if name == "esc":
                    self.query = ""
            elif name in ("backspace", "\x7f", "\x08"):
                self.query = self.query[:-1]
            elif len(name) == 1 and name.isprintable() and len(self.query) < 40:
                self.query += name
            self.pick[1] = self.list_top[1] = self.detail_scroll = 0
            return True
        if name == "q":
            return False
        if name == "/":
            self.mode, self.typing, self.only = 1, True, ""
        elif name == "esc":
            self.only = ""
            self.query = ""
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
        elif name in ("1", "2", "3", "4", "5"):
            self.mode, self.detail_scroll = int(name) - 1, 0
            self.say_tab()
        elif name == "tab":
            self.mode, self.detail_scroll = (self.mode + 1) % 5, 0
            self.say_tab()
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
            if self.mode == 3:
                link = self.sign_link()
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
                if self.data is None or not self.welcome():   # the first time sound goes on, the greeting is the test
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
            elif data[0] < 128:
                keys.append(data[:1].decode("ascii").lower())
                data = data[1:]
            else:
                # One character of several bytes (a search typed in Korean, Russian, Arabic ...).
                size = 4 if data[0] >= 0xF0 else 3 if data[0] >= 0xE0 else 2 if data[0] >= 0xC0 else 1
                keys.append(data[:size].decode("utf-8", "ignore"))
                data = data[size:]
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
    shown = None   # the picture of the globe the terminal has now: where, how big, and the globe's position
    marked = None  # the mark the terminal has now: where, and for which size of a character
    try:
        tty.setcbreak(fd)
        app.picture_cell = picture_cell(fd, out)   # also for the mark beside the name, whatever draws the globe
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
                if app.picture_cell:   # a character may have another size now; clearing the screen took the picture away
                    app.picture_cell = cell_pixels(out) or app.picture_cell
                    out.write(PICTURE_OFF + ICON_OFF)
                    shown = marked = None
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
                    globe = app.globe
                    wanted = None if app.picture is None else (app.picture, round(globe.lon, 2), round(globe.lat, 2), round(globe.zoom, 3), globe.cell)
                    drawing = ""
                    if wanted != shown:
                        if app.picture is None:
                            drawing = PICTURE_OFF
                        else:
                            x, y, cols, rows = app.picture
                            # No more pixels than are worth sending many times a second; the terminal stretches the rest.
                            scale = min(1.0, 1400 / (cols * globe.cell[0]), 1400 / (rows * globe.cell[1]))
                            drawing = picture_commands(x, y, cols, rows, *globe.picture(cols, rows, scale))
                        shown = wanted
                    mark = (app.icon, app.picture_cell) if app.icon and app.picture_cell else None
                    if mark != marked:
                        drawing += icon_commands(*app.icon, app.picture_cell) if mark else ICON_OFF
                        marked = mark
                if app.bell:
                    app.bell = False
                    out.write("\a")
                text = screen.changes()
                if drawing or text:
                    # Picture and text change in one step where the terminal can do that (others ignore the request).
                    out.write("\x1b[?2026h" + drawing + text + "\x1b[?2026l")
                    out.flush()
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        out.write((PICTURE_OFF + ICON_OFF if app.picture_cell else "") + "\x1b[?7h\x1b[?25h\x1b[?1049l")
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
    parser.add_argument("--globe", choices=("auto", "picture", "lines", "dots"),
                        help="how the globe is drawn (remembered): auto = a picture with smooth lines where the terminal can show "
                             "pictures (Kitty graphics: Ghostty, Kitty, …), else line characters; lines = line characters; dots = Braille dots")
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
    if args.globe:
        app.globe_want = args.globe
    if args.lang or args.voice or args.globe:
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
