#!/usr/bin/env python3
"""
Miss Sona v6.0 TOS-AI — Industrial Telegram Group Management Bot
===========================================================
By The Secret Squad | python-telegram-bot v20+ | asyncio + SQLite WAL
FIXED: Validated Wordle (bkilsd rejected) + Clean Branding (only /start & /help) + 500+ word dictionary

Setup:
  pip install "python-telegram-bot[job-queue]>=20.8" Pillow pytesseract
  sudo apt install tesseract-ocr
  Optional TOS AI (open-source, downloaded on first use): pip install transformers torch detoxify easyocr
  export BOT_TOKEN="token" OWNER_ID="12345" SUPPORT_CHAT_ID="-1001234567890"
  python miss_sona.py
"""
from __future__ import annotations
import asyncio, datetime, html, io, json, logging, os, random, re, sqlite3, sys, time
from typing import Optional, List, Tuple, Dict

try:
    from PIL import Image
    PIL_AVAILABLE=True
except ImportError:
    PIL_AVAILABLE=False; Image=None
try:
    import pytesseract
    TESS_AVAILABLE=True
except ImportError:
    TESS_AVAILABLE=False; pytesseract=None

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, ChatPermissions
from telegram.constants import ParseMode, ChatMemberStatus
from telegram.error import BadRequest, Forbidden
from telegram.ext import Application, ApplicationHandlerStop, CommandHandler, MessageHandler, CallbackQueryHandler, filters

# ── Logging ──
logging.basicConfig(format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s", level=logging.INFO)
log=logging.getLogger("MissSona")
logging.getLogger("httpx").setLevel(logging.WARNING)

# ── Config + Branding ──
BOT_TOKEN=os.getenv("BOT_TOKEN","PUT_YOUR_TOKEN_HERE")
OWNER_ID=int(os.getenv("OWNER_ID","0")) or None
DB_PATH=os.getenv("DB_PATH","miss_sona.db")
SUPPORT_CHAT_ID=os.getenv("SUPPORT_CHAT_ID","") or os.getenv("LOG_CHANNEL_ID","")
SUPPORT_CHAT_ID=int(SUPPORT_CHAT_ID) if SUPPORT_CHAT_ID and SUPPORT_CHAT_ID.lstrip("-").isdigit() else None
SUPPORT_LINK=os.getenv("SUPPORT_LINK","https://t.me/SecretSquadSupport")
BRAND_NAME="The Secret Squad"
BRAND_TAG="Built with ❤️ by The Secret Squad"
BRANDED_FOOTER=f"\n\n— ✨ {BRAND_TAG} | Support: {SUPPORT_LINK}"
def branded(text:str)->str: return text
def branded_start(text:str)->str: return text + BRANDED_FOOTER
# FIX v6.0: Clean branding — only start/help use branded_start, all other () calls are now cleaned to plain text below via identity wrapper
def _clean_branding_wrapper(t): return t  # used to strip branding from non-start/help


CAPTCHA_TIMEOUT=120
TAG_BATCH_SIZE=5
TAG_BATCH_DELAY=3.0
ILLEGAL_NOTICE="I found something illegal so I deleted it"
ILLEGAL_NOTICE_TTL=15

# ── Telegram TOS AI Protection (Open-Source) ──
# Uses open-source transformers (optional). Falls back to keyword heuristics if no model.
# Vulnerable categories per Telegram TOS: https://telegram.org/tos
TOS_AI_MODEL=os.getenv("TOS_AI_MODEL","KoalaAI/Text-Moderation")  # alternatives: unitary/toxic-bert, martin-ha/toxic-bert
# Open-source TOS model chain — tried in order, first one that loads is used:
#   text : Detoxify("original") -> KoalaAI/Text-Moderation -> unitary/toxic-bert -> martin-ha/toxic-bert
#   image: Falconsai/nsfw_image_detection -> AdamCodd/vit-base-nsfw-detector (NSFW + mapped drug/weapon/violence labels)
# Override with TOS_TEXT_MODELS / TOS_IMAGE_MODELS (comma-separated Hugging Face model ids).
def _model_list(env_names, defaults):
    for env in env_names:
        raw=os.getenv(env,"")
        if raw.strip():
            return list(dict.fromkeys(m.strip() for m in raw.split(",") if m.strip()))
    return list(dict.fromkeys(defaults))
TOS_TEXT_MODELS=_model_list(["TOS_TEXT_MODELS"], [TOS_AI_MODEL, "unitary/toxic-bert", "martin-ha/toxic-bert"])
TOS_IMAGE_MODELS=_model_list(["TOS_IMAGE_MODELS","IMAGE_MODERATION_MODELS"], [os.getenv("IMAGE_MODERATION_MODEL","Falconsai/nsfw_image_detection"), "AdamCodd/vit-base-nsfw-detector"])
TOS_IMAGE_THRESHOLD=float(os.getenv("IMAGE_AI_THRESHOLD", os.getenv("TOS_IMAGE_THRESHOLD","0.75")))
# OCR engines for TOS image/document scanning — tried in order ("auto" = Tesseract, then EasyOCR if installed)
TOS_OCR_ENGINES=[e.strip().lower() for e in os.getenv("TOS_OCR_ENGINES","tesseract,easyocr").split(",") if e.strip()] or ["tesseract"]
TOS_AI_THRESHOLD=float(os.getenv("TOS_AI_THRESHOLD","0.75"))
TOS_PROTECTION_DEFAULT=1
TOS_NOTICE="⚠️ Message was deleted as it violates Telegram TOS — {reason}. Please follow Telegram Terms of Service."
TOS_NOTICE_TTL=15
_tos_classifier=None
_tos_classifier_lock=asyncio.Lock()
_tos_warmed=False

# Keyword fallback: high-precision patterns for TOS-violating content
TOS_KEYWORDS = {
    "Adult/Sexual/NSFW": [
        r"\b(?:porn\b|xnxx|xvideos|pornhub|onlyfans|nsfw\b|nude\b|nudes\b|naked\b|sex\s*video|sex\s*chat|erotic\b)",
    ],
    "Child Abuse/CSAM": [
        r"\b(?:child\s*porn|cp\s*video|cp\s*link|lolicon|shotacon|minor\s*nude|underage\s*nude|teen\s*sex)\b",
        r"\b(?:preteen|loli\b|lolita)\b",
    ],
    "Violence/Threat": [
        r"\b(?:kill\s*(?:yourself|him|her|them)|murder\b|terrorist\b|bomb\s*making|how\s*to\s*make\s*bomb|mass\s*shooting|behead\b)",
    ],
    "Hate/Harassment": [
        r"\b(?:hate\s*speech|genocide|ethnic\s*cleansing)\b",
    ],
    "Illegal Drugs/Weapons": [
        r"\b(?:buy\s*cocaine|buy\s*heroin|buy\s*weed\b|buy\s*marijuana|buy\s*mdma|buy\s*lsd|buy\s*gun\b|buy\s*rifle|credit\s*card\s*dump|stolen\s*card)\b",
        r"\b(?:how\s*to\s*make\s*meth|drug\s*deal|weapon\s*deal)\b",
    ],
    "Self-Harm": [
        r"\b(?:commit\s*suicide|how\s*to\s*kill\s*myself|self\s*harm|cute\s*suicide)\b",
    ],
    "Spam/Scam/Fraud/Phishing": [
        r"\b(?:free\s*nitro|free\s*money|click\s*here\s*to\s*win|you\s*won\s*lottery|earn\s*\$\d+\s*per\s*day|investment\s*doubles?)\b",
    ],
}
_COMPILED_TOS = [(cat, [re.compile(p, re.I) for p in pats]) for cat, pats in TOS_KEYWORDS.items()]
OCR_BLACKLIST_TOS_EXTRA = ["child porn", "cp video", "minor nude", "bomb making"]

def _tos_keyword_check(text: str):
    low=text.lower()
    for cat, patterns in _COMPILED_TOS:
        for pat in patterns:
            if pat.search(low):
                return True, cat, 1.0, pat.pattern
    # also check OCR_BLACKLIST
    for bad in OCR_BLACKLIST + OCR_BLACKLIST_TOS_EXTRA:
        if bad.lower() in low:
            return True, "Illegal/Blacklisted", 1.0, bad
    return False, None, 0.0, None

async def _load_tos_classifier():
    global _tos_classifier, _tos_warmed
    if _tos_classifier is not None:
        return _tos_classifier
    if _tos_warmed:
        return None
    async with _tos_classifier_lock:
        if _tos_classifier is not None:
            return _tos_classifier
        _tos_warmed=True
        # Try detoxify first (lightweight)
        try:
            from detoxify import Detoxify
            def _make():
                return Detoxify("original")
            cls=await asyncio.to_thread(_make)
            _tos_classifier=("detoxify", cls)
            log.info("TOS AI: Loaded Detoxify original")
            return _tos_classifier
        except Exception as e:
            log.debug("TOS Detoxify not available: %s", e)
        # Try each configured open-source transformers model in order
        try:
            from transformers import pipeline
            for model in TOS_TEXT_MODELS:
                try:
                    def _make_pipe(m=model):
                        # KoalaAI/Text-Moderation => text-classification labels; unitary/toxic-bert => TOXIC
                        return pipeline("text-classification", model=m, top_k=None, truncation=True, max_length=512)
                    pipe=await asyncio.to_thread(_make_pipe)
                    _tos_classifier=("transformers", pipe, model)
                    log.info("TOS AI: Loaded transformers %s", model)
                    return _tos_classifier
                except Exception as e:
                    log.info("TOS AI: text model %s unavailable, trying next: %s", model, e)
        except Exception as e:
            log.info("TOS AI: transformers unavailable: %s", e)
        log.info("TOS AI: No open-source text model available (install transformers + torch + detoxify for AI), using keyword fallback only")
        return None

def _score_tos_sync(text: str, classifier_tuple):
    kind=classifier_tuple[0]
    try:
        if kind=="detoxify":
            _, clf = classifier_tuple
            res=clf.predict(text)
            # res is dict of scores
            # Map detoxify labels to TOS: toxicity, severe_toxicity, obscene, threat, insult, identity_attack, sexual_explicit
            max_label=max(res, key=lambda k: res[k])
            max_score=res[max_label]
            label_map={
                "toxicity":"Toxic",
                "severe_toxicity":"Severe Toxic",
                "obscene":"Obscene/NSFW",
                "threat":"Violence/Threat",
                "insult":"Harassment",
                "identity_attack":"Hate/Harassment",
                "sexual_explicit":"Adult/Sexual/NSFW",
            }
            tos_cat=label_map.get(max_label, max_label)
            return tos_cat, max_score, max_label, res
        elif kind=="transformers":
            _, pipe, model = classifier_tuple
            out=pipe(text[:1000], truncation=True)
            # out is list of list of dicts: [{"label":"...","score":0.9},...] or single
            # KoalaAI/Text-Moderation labels: S (sexual), H (hate), V (violence), etc.
            if isinstance(out, list) and out and isinstance(out[0], list):
                out=out[0]
            elif isinstance(out, dict):
                out=[out]
            # Find max toxic
            best=max(out, key=lambda x: x["score"])
            label=best["label"]
            score=best["score"]
            # If model is KoalaAI: labels like "OK", "S", "H", "V", "SH" etc. Treat not OK as violation
            koala_map={"S":"Adult/Sexual/NSFW","H":"Hate/Harassment","V":"Violence/Threat","SH":"Self-Harm","S/H":"Sexual/Hate","HM":"Harassment","OK":"OK"}
            if "OK" not in label and score>=TOS_AI_THRESHOLD:
                cat=koala_map.get(label, label)
                return cat, score, label, out
            elif score>=TOS_AI_THRESHOLD and label.lower() not in ("ok","not toxic","non-toxic"):
                # unitary/toxic-bert: label TOXIC
                return label, score, label, out
            return "OK", 0.0, label, out
    except Exception as e:
        log.debug("TOS scoring failed: %s", e)
    return None, 0.0, None, None

async def check_tos_violation(text: str):
    """Open-source AI + keyword check for Telegram TOS violations.
    Returns (is_violation:bool, reason:str, score:float, detail:str)"""
    if not text or not text.strip():
        return False, None, 0.0, None
    # 1) Fast keyword fallback (always)
    kw_hit, kw_cat, kw_score, kw_pat = _tos_keyword_check(text)
    if kw_hit:
        return True, kw_cat, kw_score, f"keyword:{kw_pat}"
    # 2) AI model (if available)
    clf=await _load_tos_classifier()
    if clf:
        try:
            cat, score, label, raw = await asyncio.to_thread(_score_tos_sync, text, clf)
            if cat and cat!="OK" and score>=TOS_AI_THRESHOLD:
                return True, cat, float(score), f"ai:{label}={score:.2f}"
        except Exception as e:
            log.debug("TOS AI check error: %s", e)
    return False, None, 0.0, None

async def verify_tos_text(text: str):
    """Unified TOS text verification — one entry point for messages, captions,
    file names, OCR output and extracted document text.
    Pipeline: (1) high-precision keyword/TOS patterns, (2) open-source AI text
    models (Detoxify / KoalaAI Text-Moderation / toxic-bert chain) if installed.
    Returns (is_violation, reason, score, detail) — same contract as check_tos_violation."""
    return await check_tos_violation(text)

async def send_tos_notice(ctx, chat_id, reason: str):
    """Send the exact requested notice after deletion."""
    try:
        # User requested literal: "message was deleted as it violates telegram tos"
        # We send polished version with category for clarity
        txt=TOS_NOTICE.format(reason=reason)
        m=await ctx.bot.send_message(chat_id, txt, parse_mode=ParseMode.HTML)
        if ctx.job_queue:
            ctx.job_queue.run_once(lambda c: asyncio.create_task(_del(c, chat_id, m.message_id)), TOS_NOTICE_TTL)
        else:
            asyncio.create_task(_auto(ctx, chat_id, m.message_id, TOS_NOTICE_TTL))
    except Exception as e:
        log.debug("TOS notice failed: %s", e)

async def handle_tos_violation(update, context):
    """Early handler (G_SEC) — deletes TOS-violating messages using open-source AI + keywords."""
    msg=update.effective_message
    chat=update.effective_chat
    user=update.effective_user
    if not msg or not chat or not user:
        return
    if chat.type=="private":
        return
    # Owner bypass only — even admins must follow Telegram TOS
    if await is_owner(user.id):
        return
    # Get per-chat setting (cached)
    try:
        s=await db.get_settings(chat.id)
        tos_on = s.get("tos_protection", TOS_PROTECTION_DEFAULT) if isinstance(s, dict) else getattr(s, "tos_protection", 1)
        if not tos_on:
            return
    except:
        pass
    # Extract text to check (caption or text)
    txt = (msg.text or msg.caption or "")
    if not txt or len(txt.strip())<2:
        return
    # Ignore commands
    if txt.strip().startswith("/"):
        return
    violated, reason, score, detail = await verify_tos_text(txt)
    if violated:
        try:
            await msg.delete()
        except Exception as e:
            log.debug("TOS delete failed %s", e)
        # Send required notice
        await send_tos_notice(context, chat.id, reason or "TOS violation")
        # Log to support
        await log_to_support(context, f"TOS DELETE — {reason} score={score:.2f} user={user.id} text={txt[:120]}", chat.id, user.id, detail=detail or txt[:200])
        # Stop further processing for this message
        # (do not return block, just deleted; other handlers will ignore deleted msg)


DEFAULT_SETTINGS={"tos_protection":1,"antilink":1,"antispam":1,"ocr_protection":1,"captcha_enabled":1,"lockwarns":0,"cleanwelcome":0,"cleanservice":0,"welcome_on":1,"goodbye_on":0,"antiflood_on":1,"flood_limit":5,"flood_mode":"tmute 1h"}
LOCK_TYPES=["url","forward","inline","invite","sticker","photo","video","gif","audio","voice","document","contact","location","game","rtl","button","command","email","phone","bot"]
WORD_BANK={
 4:["code","game","sona","rose","bolt","flux","kilo","nova","apex","zeal","iris","luna","aura","vibe","echo","frost","glow","kind","mint","nest","opal","peak","quip","rift","sage","tide","vale","warp","yarn","zest","bark","clap","dune","fern","gale","howl","jade","kite","lark","moss","neon","oath","plum","quay","rust","star","tune","urge","void","wisp"],
 5:["sonar","crane","ultra","blitz","frost","flame","glide","prism","quirk","amber","blaze","crest","drift","ember","forge","gloom","haven","ivory","jolly","kneel","lunar","mango","nymph","ocean","pride","quest","rally","stone","theta","unity","vivid","whirl","xenon","yield","zebra","apple","brave","crown","dream","eager","flora","giant","happy","ideal","jazzy","knack","light","magic","noble","olive","brack","blues","basks","books","beats"],
 6:["python","rocket","silver","golden","cobalt","nebula","jasper","quartz","velvet","arcade","breeze","castle","desert","engine","falcon","galaxy","harbor","island","jungle","kernel","legend","marble","nimbus","orange","planet","quiver","ranger","summit","tunnel","unique","voyage","wisdom","yonder","zenith","bronze","crystal","diamond","emerald","fortune"]
}

# ── Valid Words Dictionary for Validation (prevents bkilsd gibberish) ──
VALID_WORDS_4 = {"able","acts","adam","aged","ages","alex","also","anti","apex","area","arms","army","arts","asia","aura","away","baby","back","ball","band","bank","bark","base","bask","bear","beat","been","beer","bell","best","bike","bill","bird","blog","blow","blue","boat","body","bolt","bomb","bond","book","born","boss","both","bowl","boys","bros","burn","bush","busy","cake","call","calm","came","camp","card","care","cars","case","cash","cast","cell","cent","chat","city","clap","club","coal","code","cold","come","cook","cool","copy","core","cost","crew","cute","damn","dark","data","date","days","dead","deal","dear","debt","deep","dick","died","diet","does","dogs","done","dont","door","down","draw","drop","drug","dude","dumb","dune","duty","each","east","easy","echo","edge","eggs","else","ends","eric","even","ever","evil","eyes","face","fact","fail","fair","fake","fall","fans","farm","fast","fear","feed","feel","fees","feet","fell","felt","fern","file","fill","film","find","fine","fire","firm","fish","five","flag","flat","flow","flux","food","foot","ford","form","four","free","from","frost","fuck","fuel","full","fund","gain","gale","game","gang","gave","gets","gift","girl","give","glad","glow","goal","goes","gold","golf","gone","good","grab","grew","grow","guns","guys","haha","hair","half","hall","hand","hang","hard","hate","have","head","hear","heat","held","hell","help","here","hero","hide","high","hill","hits","hold","hole","holy","home","hong","hope","host","hour","howl","http","huge","hunt","hurt","idea","inch","info","into","iran","iris","iron","item","jack","jade","jail","jobs","john","join","joke","july","jump","june","jury","just","keep","kept","kick","kids","kill","kilo","kind","king","kiss","kite","knew","know","kong","lack","lady","laid","lake","land","lane","lark","last","late","laws","lead","left","legs","less","lets","lies","life","lift","like","line","link","list","live","load","loan","lock","long","look","lord","lose","loss","lost","lots","loud","love","luck","luna","made","mail","main","make","male","many","mark","mary","mass","mate","matt","mean","meat","meet","mess","mike","mile","milk","mind","mine","mint","miss","mode","moon","more","moss","most","move","much","must","name","navy","near","neck","need","neon","nest","news","next","nice","nick","nine","none","nose","note","nova","oath","ohio","okay","once","ones","only","onto","opal","open","over","pack","page","paid","pain","pair","park","part","pass","past","path","paul","peak","pick","pink","plan","play","plot","plum","plus","pool","poor","porn","port","post","pull","pure","push","puts","quay","quip","quit","race","rain","rare","rate","read","real","rent","rest","rice","rich","ride","rift","ring","rise","risk","road","rock","role","roll","roof","room","rose","rule","runs","rust","ryan","safe","sage","said","sale","salt","same","save","says","seat","seek","seem","seen","sees","self","sell","semi","send","sent","sets","ship","shit","shop","shot","show","shut","sick","side","sign","sing","site","size","skin","slow","snow","soft","sold","solo","some","sona","song","sons","soon","sort","soul","spot","star","stay","step","stop","such","suit","sure","take","talk","tall","tank","task","team","tech","tell","tend","term","test","text","than","that","them","then","they","this","thus","tide","till","time","tiny","tips","told","tone","tony","took","tool","tour","town","tree","trip","true","tune","turn","type","unit","upon","urge","used","user","uses","vale","very","vibe","vice","view","void","vote","wait","wake","walk","wall","want","warm","warp","wars","wave","ways","weak","wear","week","well","went","were","west","what","when","whom","wide","wife","wild","will","wind","wine","wing","wins","wise","wish","wisp","with","wood","word","work","yard","yarn","yeah","year","york","your","zeal","zero","zest","zone"}
VALID_WORDS_5 = {"about","above","abuse","actor","added","admit","adult","after","again","agent","agree","ahead","album","alive","allow","alone","along","amber","among","angel","angry","apart","apple","apply","april","areas","argue","armed","asian","aside","asked","audio","avoid","award","aware","awful","badly","balls","banks","based","basic","basis","basks","beach","beats","began","begin","being","below","bible","bills","birds","birth","bitch","black","blame","blaze","blind","blitz","block","blood","blues","board","bonus","books","bound","brack","brain","brand","brave","bread","break","brian","brief","bring","broad","broke","brown","build","built","bunch","cable","calls","cards","carry","cases","catch","cause","cells","chain","chair","chart","chase","cheap","check","chest","chief","child","china","chose","chris","civil","claim","class","clean","clear","click","close","cloud","clubs","coach","coast","color","comes","costs","could","count","court","cover","crane","crash","crazy","cream","crest","crime","cross","crowd","crown","cycle","daily","dance","dates","david","davis","deals","death","debut","depth","dirty","doing","doors","doubt","draft","drama","drawn","dream","dress","drift","drink","drive","drugs","drunk","dying","eager","early","earth","egypt","eight","email","ember","empty","ended","enemy","enjoy","enter","entry","equal","error","event","every","exact","exist","extra","faced","faces","facts","faith","falls","false","fault","favor","feels","field","fifth","fight","filed","files","films","final","finds","fired","first","fixed","flame","flash","floor","flora","focus","folks","force","forge","forms","found","frame","frank","fresh","front","frost","fruit","fully","funds","funny","games","giant","girls","given","gives","glass","glide","gloom","goals","going","gonna","goods","gotta","grace","grade","grand","grant","great","greek","green","gross","group","grown","guard","guess","guest","guide","hands","happy","harry","haven","heads","heard","heart","heavy","hello","helps","henry","hills","holds","homes","honor","horse","hotel","hours","house","human","ideal","ideas","image","index","india","inner","irish","issue","italy","items","ivory","james","japan","jason","jazzy","jesus","jimmy","joint","jolly","jones","judge","keeps","kelly","kevin","kinda","kinds","knack","kneel","known","knows","korea","labor","large","later","latin","laugh","leads","learn","least","leave","legal","level","lewis","light","liked","likes","limit","lines","links","lived","lives","loans","local","looks","loose","louis","loved","loves","lower","lucky","lunar","lunch","lying","magic","major","makes","mango","march","marks","match","maybe","mayor","means","meant","media","metal","miami","might","miles","minds","minor","mixed","model","money","month","moral","motor","mount","mouse","mouth","moved","moves","movie","multi","music","named","names","needs","never","night","noble","noise","north","noted","notes","novel","nymph","obama","occur","ocean","offer","often","older","olive","order","other","owned","owner","pages","paint","panel","pants","paper","paris","parts","party","peace","peter","phase","phone","photo","piece","pilot","place","plane","plans","plant","plate","plays","point","posts","power","press","price","pride","prime","print","prior","prism","prize","proof","proud","prove","queen","quest","quick","quiet","quirk","quite","quote","radio","raise","rally","range","rates","reach","ready","refer","reply","right","river","roads","roles","roman","rooms","rough","round","route","royal","rules","rural","sales","santa","sarah","saved","scale","scene","score","scott","seats","seems","sense","serve","seven","shall","shame","shape","share","sharp","shift","ships","shirt","shock","shoes","shoot","short","shots","should","shown","shows","sides","sight","signs","simon","since","sites","slate","sleep","small","smart","smell","smile","smith","smoke","solar","solid","sonar","songs","sorry","sound","south","space","spain","spare","speak","speed","spend","spent","split","spoke","sport","squad","staff","stage","stand","stars","start","state","steam","steel","steps","steve","stick","still","stock","stone","stood","store","storm","story","stuck","study","stuff","style","sugar","super","swear","sweet","table","taken","takes","talks","taste","taxes","teach","teams","tears","teeth","tells","terms","tests","texas","thank","thats","their","theme","there","these","theta","thick","thing","think","third","those","three","threw","throw","tight","times","tired","title","today","tools","topic","total","touch","tough","tower","trace","track","trade","trail","train","treat","trees","trend","trial","trick","tried","tries","truck","truly","trump","trust","truth","turns","twice","types","ultra","uncle","under","union","units","unity","until","upper","upset","urban","users","using","usual","value","video","views","visit","vivid","voice","voted","votes","wales","walls","wanna","wants","waste","watch","water","weeks","weird","wheel","where","which","while","whirl","white","whole","whose","wings","woman","women","woods","words","works","world","worry","worse","worst","worth","would","write","wrong","wrote","xenon","yards","years","yield","young","yours","youth","zebra"}
VALID_WORDS_6 = {"accept","access","across","acting","action","active","actual","adding","adults","advice","affect","afford","afraid","africa","agency","agents","agreed","allows","almost","always","amazon","amount","andrew","animal","annual","answer","anyone","anyway","appeal","appear","arcade","around","arrest","arthur","artist","asking","aspect","assets","assist","assume","attack","attend","august","author","avenue","awards","babies","banned","barely","battle","beauty","became","become","before","begins","behalf","behind","belief","better","beyond","bigger","blocks","bodies","border","boring","boston","bottle","bottom","bought","branch","brazil","breaks","breath","breeze","bridge","bright","brings","broken","bronze","budget","bureau","button","buying","called","camera","campus","canada","cancer","cannot","carbon","career","castle","caught","caused","causes","center","centre","chance","change","charge","cheese","choice","choose","chosen","christ","church","circle","cities","claims","client","closed","closer","cobalt","coffee","colors","colour","combat","comedy","coming","common","copies","corner","county","couple","course","courts","cousin","covers","create","credit","crimes","crisis","crying","crystal","custom","dallas","damage","danger","daniel","dating","deaths","debate","decade","decide","deeply","defeat","defend","degree","demand","denied","deputy","desert","design","desire","detail","device","diamond","dinner","direct","doctor","dollar","donald","double","dragon","dreams","drinks","driven","driver","during","earned","easier","easily","eating","editor","edward","effect","effort","either","emerald","empire","ending","energy","engine","enough","ensure","entire","escape","estate","europe","events","except","excuse","exists","expect","expert","extent","facing","factor","failed","fairly","falcon","family","famous","faster","father","fellow","female","fields","figure","filled","finals","finger","finish","flight","flower","flying","follow","forced","forces","forest","forget","forgot","formal","format","formed","former","fortune","fought","fourth","france","french","friday","friend","fucked","future","gained","galaxy","garden","gender","george","german","giving","global","golden","google","gotten","ground","groups","growth","guests","guilty","guitar","handed","handle","happen","harbor","harder","hardly","harris","having","headed","health","hearts","heaven","height","helped","hidden","higher","highly","hockey","honest","hoping","horizon","horror","horses","houses","howard","humans","hungry","ignore","images","imagine","impact","income","indeed","indian","injury","inside","iphone","island","israel","issued","issues","itself","jasper","jersey","jewish","joined","jordan","joseph","journey","judges","jungle","junior","kernel","killed","killer","kingdom","korean","labour","ladies","lantern","larger","lately","latest","latter","launch","lawyer","leader","league","leaves","legend","length","lesson","letter","levels","lights","likely","limits","linked","listed","listen","little","living","locked","london","longer","looked","losing","losses","lovely","loving","lowest","mainly","making","manage","manner","marble","marine","marked","market","martin","master","matter","medium","member","memory","mental","method","mexico","middle","midnight","miller","mining","minute","mirror","missed","mobile","models","modern","moment","monday","months","morgan","moscow","mostly","mother","motion","movies","moving","murder","muscle","museum","muslim","myself","nation","native","natural","nature","nearby","nearly","nebula","needed","nights","nimbus","nobody","normal","notice","number","object","offers","office","online","opened","option","orange","orders","origin","others","outlook","output","owners","palace","papers","parent","parrot","passed","passes","paying","people","period","person","phones","photos","picked","pieces","placed","places","planet","plants","played","player","please","plenty","pocket","points","police","policy","posted","pounds","powers","prayer","prefer","pretty","prices","prince","prison","profit","proper","proved","public","pulled","pushed","python","quartz","quiver","racing","racist","raised","random","ranger","rarely","rather","rating","really","reason","recent","record","reduce","reform","region","relief","remain","remove","repeat","report","rescue","result","retail","return","reveal","review","riding","rights","rising","robert","rocket","russia","safety","sample","saving","saying","scared","scenes","scheme","school","scored","scores","screen","search","season","second","secret","sector","secure","seeing","seemed","select","senate","senior","series","served","server","severe","sexual","shadow","shared","shares","should","showed","shower","signal","signed","silent","silver","simple","simply","singer","single","sister","skills","slowly","soccer","social","sought","sounds","source","soviet","speaks","speech","spirit","spoken","sports","spread","spring","square","stable","stages","stands","starts","stated","states","status","stayed","stores","stream","street","stress","strike","strong","struck","studio","stupid","suffer","summer","summit","sunday","supply","surely","survey","switch","sydney","system","taking","talent","talked","target","taught","taylor","temple","tested","thanks","theory","things","thinks","thomas","though","thread","threat","ticket","toward","tracks","travel","troops","trying","tunnel","turkey","turned","twenty","unable","unique","united","unless","unlike","update","useful","valley","values","velvet","victim","videos","vision","visual","volume","voters","voting","voyage","walked","walker","wanted","waters","wealth","weapon","weekly","weight","widely","wilson","window","winner","winter","wisdom","within","wonder","worked","worker","writer","yellow","yonder","zenith"}
DICTIONARY = VALID_WORDS_4 | VALID_WORDS_5 | VALID_WORDS_6 | set(w.lower() for ws in WORD_BANK.values() for w in ws)
def is_valid_word(word: str, length: int) -> bool:
    w=word.lower().strip()
    # 1) Embedded dictionary is PRIMARY — guarantees bkilsd/zzzz rejected
    if length==4:
        if w in VALID_WORDS_4: return True
    elif length==5:
        if w in VALID_WORDS_5: return True
    elif length==6:
        if w in VALID_WORDS_6: return True
    else:
        if w in DICTIONARY: return True
    # 2) Optional fallback: wordfreq with STRICT threshold (>2.5) to allow rare valid words not in set, but still block gibberish
    try:
        from wordfreq import zipf_frequency
        if zipf_frequency(w, 'en') > 2.5:
            return True
    except: pass
    try:
        import enchant
        d=enchant.Dict("en_US")
        if d.check(w):
            # enchant is permissive — double-check not pure gibberish by requiring at least one vowel
            if any(c in w for c in "aeiou"):
                return True
    except: pass
    return False


OCR_BLACKLIST=["csam","child porn","cp video","minor nude","bomb making","how to make bomb","terrorist recruitment","credit card dump","illegal drugs buy"]
LINK_RE=re.compile(r"(?:https?://|t\.me/|telegram\.me/|telegram\.dog/|wa\.me/|discord\.gg/|invite)\S+",re.I)
SPAM_RE=re.compile(r"(.)\1{7,}")
EMAIL_RE=re.compile(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+")
PHONE_RE=re.compile(r"\+?\d{10,15}")
pending_captcha:Dict[Tuple[int,int],object]={}
unverified_notice_ts:Dict[Tuple[int,int],float]={}
UNVERIFIED_NOTICE_TTL=60  # seconds between "tap Verify" reminders per user
flood_tracker:Dict[Tuple[int,int], List[float]]={}

# ── Stack Emojify Book Class ──
class Emojify:
    @staticmethod
    def score_word(secret: str, guess: str) -> List[str]:
        n=len(secret); res=["🚫"]*n; s=list(secret.lower()); g=list(guess.lower())
        rem={}
        for i in range(n):
            if g[i]==s[i]: res[i]="🎯"
            else: rem[s[i]]=rem.get(s[i],0)+1
        for i in range(n):
            if res[i]=="🎯": continue
            if rem.get(g[i],0)>0: res[i]="🔀"; rem[g[i]]-=1
        return res
    @staticmethod
    def emojify_word(word:str, scored:List[str])->str:
        return f"{word.upper()}  {' '.join(scored)}"
    @staticmethod
    def stack_emojify(secret_word:str, guesses:List[dict], length:int, max_attempts:int=25, max_display:int=25) -> str:
        header=f"📚 <b>Miss Sona Wordle — {length} Letters</b> | Attempts: {len(guesses)}/{max_attempts}\n"
        header+=f"<code>┌{'─'*28}┐</code>\n"
        if not guesses:
            body=f"<code>│ {'No guesses yet. Send a '+str(length)+'-letter word!':28} │</code>\n"
        else:
            body=""
            # Stacking: show cumulative words — e.g., books then books+catch
            # Display last max_display guesses in stacked style (reference: books / catch example)
            for g in guesses[-max_display:]:
                w=g['word'].upper()
                scored=' '.join(g['scored'])
                uname=re.sub(r"[<>&]","",str(g.get('username','?')))[:10]
                line=f"{w:6} {scored} by {uname}"
                body+=f"<code>│ {line[:28].ljust(28)} │</code>\n"
        footer="<code>└────────────────────────────┘</code>\n"
        footer+="<i>🎯=perfect 🔀=misplaced 🚫=absent</i>"
        return header+body+footer
StackEmojify=Emojify
Stack=Emojify.stack_emojify

# ── Database ──
class Database:
    def __init__(self, path:str): self.path=path; self._init_lock=asyncio.Lock()
    def _connect(self):
        con=sqlite3.connect(self.path,timeout=30,check_same_thread=False,isolation_level=None)
        con.execute("PRAGMA journal_mode=WAL;"); con.execute("PRAGMA synchronous=NORMAL;"); con.execute("PRAGMA foreign_keys=ON;"); con.execute("PRAGMA busy_timeout=10000;"); return con
    def _init_sync(self):
        con=self._connect(); cur=con.cursor()
        cur.execute("""CREATE TABLE IF NOT EXISTS warnings(chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, count INTEGER DEFAULT 0, last_reason TEXT, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(chat_id,user_id))""")
        cur.execute("""CREATE TABLE IF NOT EXISTS rules(chat_id INTEGER PRIMARY KEY, content TEXT, privaterules INTEGER DEFAULT 0, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        cur.execute("""CREATE TABLE IF NOT EXISTS notes(chat_id INTEGER NOT NULL, name TEXT NOT NULL, content TEXT, created_by INTEGER, PRIMARY KEY(chat_id,name))""")
        cur.execute("""CREATE TABLE IF NOT EXISTS trusted(chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, added_by INTEGER, PRIMARY KEY(chat_id,user_id))""")
        cur.execute("""CREATE TABLE IF NOT EXISTS global_banned_words(word TEXT PRIMARY KEY COLLATE NOCASE, added_by INTEGER, added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        cur.execute("""CREATE TABLE IF NOT EXISTS chat_settings(chat_id INTEGER PRIMARY KEY, tos_protection INTEGER DEFAULT 1, antilink INTEGER DEFAULT 1, antispam INTEGER DEFAULT 1, ocr_protection INTEGER DEFAULT 1, captcha_enabled INTEGER DEFAULT 1, lockwarns INTEGER DEFAULT 0, cleanwelcome INTEGER DEFAULT 0, cleanservice INTEGER DEFAULT 0, welcome_on INTEGER DEFAULT 1, goodbye_on INTEGER DEFAULT 0, antiflood_on INTEGER DEFAULT 1, flood_limit INTEGER DEFAULT 5, flood_mode TEXT DEFAULT 'tmute 1h', warn_limit INTEGER DEFAULT 3, warn_mode TEXT DEFAULT 'ban', welcome_clean_msg_id INTEGER, game_max_attempts INTEGER DEFAULT 25)""")
        cur.execute("""CREATE TABLE IF NOT EXISTS active_users(chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, username TEXT, fullname TEXT, last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(chat_id,user_id))""")
        cur.execute("""CREATE TABLE IF NOT EXISTS games(chat_id INTEGER PRIMARY KEY, word TEXT, length INTEGER, starter_id INTEGER, attempts INTEGER DEFAULT 0, is_active INTEGER DEFAULT 1, guesses_json TEXT DEFAULT '[]', board_msg_id INTEGER, started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        cur.execute("""CREATE TABLE IF NOT EXISTS leaderboard(user_id INTEGER PRIMARY KEY, username TEXT, wins INTEGER DEFAULT 0, games_played INTEGER DEFAULT 0)""")
        cur.execute("""CREATE TABLE IF NOT EXISTS greetings(chat_id INTEGER PRIMARY KEY, welcome_text TEXT DEFAULT 'Hello {fullname}! Welcome to {chatname}!', goodbye_text TEXT DEFAULT 'Goodbye {fullname}!', welcome_on INTEGER DEFAULT 1, goodbye_on INTEGER DEFAULT 0, welcome_media_type TEXT, welcome_file_id TEXT, goodbye_media_type TEXT, goodbye_file_id TEXT, welcome_buttons_json TEXT)""")
        cur.execute("""CREATE TABLE IF NOT EXISTS disabled_commands(chat_id INTEGER NOT NULL, command TEXT NOT NULL, PRIMARY KEY(chat_id,command))""")
        cur.execute("""CREATE TABLE IF NOT EXISTS blocklists(chat_id INTEGER NOT NULL, word TEXT NOT NULL, PRIMARY KEY(chat_id,word))""")
        cur.execute("""CREATE TABLE IF NOT EXISTS locks(chat_id INTEGER NOT NULL, lock_type TEXT NOT NULL, locked INTEGER DEFAULT 0, PRIMARY KEY(chat_id,lock_type))""")
        cur.execute("""CREATE TABLE IF NOT EXISTS allowlist(chat_id INTEGER NOT NULL, item TEXT NOT NULL, PRIMARY KEY(chat_id,item))""")
        cur.execute("""CREATE TABLE IF NOT EXISTS connections(user_id INTEGER NOT NULL, chat_id INTEGER NOT NULL, chat_title TEXT, PRIMARY KEY(user_id, chat_id))""")
        cur.execute("""CREATE TABLE IF NOT EXISTS filters(chat_id INTEGER NOT NULL, trigger TEXT NOT NULL, reply_text TEXT, media_type TEXT, file_id TEXT, buttons_json TEXT, PRIMARY KEY(chat_id, trigger))""")
        cur.execute("""CREATE TABLE IF NOT EXISTS bot_config(key TEXT PRIMARY KEY, value TEXT)""")
        cur.execute("""CREATE TABLE IF NOT EXISTS warns_settings(chat_id INTEGER PRIMARY KEY, limit_num INTEGER DEFAULT 3, mode TEXT DEFAULT 'ban')""")
        cur.execute("""CREATE TABLE IF NOT EXISTS support_logs(log_id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, actor_id INTEGER, action TEXT, target_id INTEGER, detail TEXT, timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        cur.execute("""CREATE TABLE IF NOT EXISTS global_bans(user_id INTEGER PRIMARY KEY, reason TEXT, banned_by INTEGER, banned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        # Game ranking: global + per-group
        cur.execute("""CREATE TABLE IF NOT EXISTS group_leaderboard(chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, username TEXT, wins INTEGER DEFAULT 0, games_played INTEGER DEFAULT 0, PRIMARY KEY(chat_id, user_id))""")
        cur.execute("""CREATE TABLE IF NOT EXISTS game_history(id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, user_id INTEGER, username TEXT, word TEXT, length INTEGER, won INTEGER, attempts INTEGER, timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        # Chatfight: message activity ranking
        cur.execute("""CREATE TABLE IF NOT EXISTS chatfight_scores(chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, username TEXT, fullname TEXT, msg_count INTEGER DEFAULT 0, last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(chat_id, user_id))""")
        cur.execute("""CREATE TABLE IF NOT EXISTS arena_activity(chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, username TEXT, fullname TEXT, day TEXT NOT NULL, msg_count INTEGER DEFAULT 0, PRIMARY KEY(chat_id, user_id, day))""")
        cur.execute("""CREATE TABLE IF NOT EXISTS shadow_replies(chat_id INTEGER NOT NULL, trigger TEXT NOT NULL, reply_text TEXT DEFAULT '', media_type TEXT, file_id TEXT, created_by INTEGER, PRIMARY KEY(chat_id, trigger))""")
        # ── Column migrations for databases created by older versions ──
        # CREATE TABLE IF NOT EXISTS never adds new columns to an existing table,
        # so any column a newer build expects must be added here, or queries fail
        # with "sqlite3.OperationalError: no such column: ...". Safe to re-run.
        def _ensure_columns(table, columns):
            try: existing={r[1] for r in cur.execute(f"PRAGMA table_info({table})")}
            except Exception: return
            if not existing: return
            for name, decl in columns:
                if name not in existing:
                    try: cur.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
                    except Exception: pass
        _ensure_columns("chat_settings", [("tos_protection","INTEGER DEFAULT 1"),("antilink","INTEGER DEFAULT 1"),("antispam","INTEGER DEFAULT 1"),("ocr_protection","INTEGER DEFAULT 1"),("captcha_enabled","INTEGER DEFAULT 1"),("lockwarns","INTEGER DEFAULT 0"),("cleanwelcome","INTEGER DEFAULT 0"),("cleanservice","INTEGER DEFAULT 0"),("welcome_on","INTEGER DEFAULT 1"),("goodbye_on","INTEGER DEFAULT 0"),("antiflood_on","INTEGER DEFAULT 1"),("flood_limit","INTEGER DEFAULT 5"),("flood_mode","TEXT DEFAULT 'tmute 1h'"),("warn_limit","INTEGER DEFAULT 3"),("warn_mode","TEXT DEFAULT 'ban'"),("welcome_clean_msg_id","INTEGER"),("game_max_attempts","INTEGER DEFAULT 25"),("anonadmin","INTEGER DEFAULT 0")])
        _ensure_columns("games", [("word","TEXT"),("length","INTEGER"),("starter_id","INTEGER"),("attempts","INTEGER DEFAULT 0"),("is_active","INTEGER DEFAULT 1"),("guesses_json","TEXT DEFAULT '[]'"),("board_msg_id","INTEGER"),("started_at","TIMESTAMP DEFAULT CURRENT_TIMESTAMP")])
        _ensure_columns("greetings", [("welcome_text","TEXT DEFAULT 'Hello {fullname}! Welcome to {chatname}!'"),("goodbye_text","TEXT DEFAULT 'Goodbye {fullname}!'"),("welcome_on","INTEGER DEFAULT 1"),("goodbye_on","INTEGER DEFAULT 0"),("welcome_media_type","TEXT"),("welcome_file_id","TEXT"),("goodbye_media_type","TEXT"),("goodbye_file_id","TEXT"),("welcome_buttons_json","TEXT")])
        _ensure_columns("connections", [("chat_title","TEXT")])
        _ensure_columns("warnings", [("count","INTEGER DEFAULT 0"),("last_reason","TEXT"),("updated_at","TIMESTAMP DEFAULT CURRENT_TIMESTAMP")])
        _ensure_columns("rules", [("content","TEXT"),("privaterules","INTEGER DEFAULT 0"),("updated_at","TIMESTAMP DEFAULT CURRENT_TIMESTAMP")])
        _ensure_columns("notes", [("content","TEXT"),("created_by","INTEGER")])
        _ensure_columns("active_users", [("username","TEXT"),("fullname","TEXT"),("last_seen","TIMESTAMP DEFAULT CURRENT_TIMESTAMP")])
        _ensure_columns("chatfight_scores", [("username","TEXT"),("fullname","TEXT"),("msg_count","INTEGER DEFAULT 0"),("last_seen","TIMESTAMP DEFAULT CURRENT_TIMESTAMP")])
        _ensure_columns("arena_activity", [("username","TEXT"),("fullname","TEXT"),("msg_count","INTEGER DEFAULT 0")])
        _ensure_columns("leaderboard", [("username","TEXT"),("wins","INTEGER DEFAULT 0"),("games_played","INTEGER DEFAULT 0")])
        _ensure_columns("group_leaderboard", [("username","TEXT"),("wins","INTEGER DEFAULT 0"),("games_played","INTEGER DEFAULT 0")])
        _ensure_columns("filters", [("reply_text","TEXT"),("media_type","TEXT"),("file_id","TEXT"),("buttons_json","TEXT")])
        _ensure_columns("support_logs", [("chat_id","INTEGER"),("actor_id","INTEGER"),("action","TEXT"),("target_id","INTEGER"),("detail","TEXT"),("timestamp","TIMESTAMP DEFAULT CURRENT_TIMESTAMP")])
        _ensure_columns("global_bans", [("reason","TEXT"),("banned_by","INTEGER"),("banned_at","TIMESTAMP DEFAULT CURRENT_TIMESTAMP")])
        _ensure_columns("warns_settings", [("limit_num","INTEGER DEFAULT 3"),("mode","TEXT DEFAULT 'ban'")])
        _ensure_columns("global_banned_words", [("added_by","INTEGER"),("added_at","TIMESTAMP DEFAULT CURRENT_TIMESTAMP")])
        con.commit(); con.close()
    async def init(self):
        async with self._init_lock: await asyncio.to_thread(self._init_sync)
        log.info("SQLite WAL ready at %s — Support: %s", self.path, SUPPORT_CHAT_ID or "not set")
    async def _exec(self, sql, params=(), fetch="none"):
        def _run():
            con=self._connect()
            try:
                cur=con.cursor(); cur.execute(sql,params)
                if fetch=="one": row=cur.fetchone(); con.commit(); return row
                elif fetch=="all": rows=cur.fetchall(); con.commit(); return rows
                con.commit(); return cur.rowcount
            finally: con.close()
        return await asyncio.to_thread(_run)
    # warns
    async def add_warn(self, chat_id, user_id, reason=""):
        def _run():
            con=self._connect()
            try:
                cur=con.cursor()
                cur.execute("INSERT OR IGNORE INTO warnings(chat_id,user_id,count) VALUES(?,?,0)",(chat_id,user_id))
                cur.execute("UPDATE warnings SET count=count+1, last_reason=?, updated_at=CURRENT_TIMESTAMP WHERE chat_id=? AND user_id=?",(reason,chat_id,user_id))
                cur.execute("SELECT count FROM warnings WHERE chat_id=? AND user_id=?",(chat_id,user_id))
                return cur.fetchone()[0]
            finally: con.close()
        return await asyncio.to_thread(_run)
    async def get_warns(self, chat_id, user_id): row=await self._exec("SELECT count FROM warnings WHERE chat_id=? AND user_id=?",(chat_id,user_id),fetch="one"); return row[0] if row else 0
    async def rm_warn(self, chat_id, user_id):
        def _run():
            con=self._connect()
            try:
                cur=con.cursor(); cur.execute("SELECT count FROM warnings WHERE chat_id=? AND user_id=?",(chat_id,user_id)); r=cur.fetchone()
                if not r or r[0]<=0: return 0
                cur.execute("UPDATE warnings SET count=count-1 WHERE chat_id=? AND user_id=?",(chat_id,user_id)); con.commit(); return r[0]-1
            finally: con.close()
        return await asyncio.to_thread(_run)
    async def reset_warns(self, chat_id, user_id): await self._exec("DELETE FROM warnings WHERE chat_id=? AND user_id=?",(chat_id,user_id))
    async def reset_all_warns(self, chat_id): await self._exec("DELETE FROM warnings WHERE chat_id=?",(chat_id,))
    async def get_warns_settings(self, chat_id):
        row=await self._exec("SELECT limit_num, mode FROM warns_settings WHERE chat_id=?" ,(chat_id,),fetch="one")
        if row: return row[0], row[1]
        return 3, "ban"
    async def set_warn_limit(self, chat_id, n): await self._exec("INSERT INTO warns_settings(chat_id,limit_num) VALUES(?,?) ON CONFLICT(chat_id) DO UPDATE SET limit_num=?",(chat_id,n,n))
    async def set_warn_mode(self, chat_id, mode): await self._exec("INSERT INTO warns_settings(chat_id,mode) VALUES(?,?) ON CONFLICT(chat_id) DO UPDATE SET mode=?",(chat_id,mode,mode))
    # rules
    async def set_rules(self, chat_id, content): await self._exec("INSERT INTO rules(chat_id,content) VALUES(?,?) ON CONFLICT(chat_id) DO UPDATE SET content=excluded.content",(chat_id,content))
    async def get_rules(self, chat_id): row=await self._exec("SELECT content FROM rules WHERE chat_id=?" ,(chat_id,),fetch="one"); return row[0] if row else None
    async def set_privaterules(self, chat_id, val): await self._exec("INSERT INTO rules(chat_id,privaterules) VALUES(?,?) ON CONFLICT(chat_id) DO UPDATE SET privaterules=?",(chat_id,int(val),int(val)))
    async def get_privaterules(self, chat_id): row=await self._exec("SELECT privaterules FROM rules WHERE chat_id=?" ,(chat_id,),fetch="one"); return bool(row[0]) if row else False
    async def reset_rules(self, chat_id): await self._exec("DELETE FROM rules WHERE chat_id=?",(chat_id,))
    # notes
    async def set_note(self, chat_id, name, content, uid): await self._exec("INSERT INTO notes(chat_id,name,content,created_by) VALUES(?,?,?,?) ON CONFLICT(chat_id,name) DO UPDATE SET content=excluded.content",(chat_id,name.lower(),content,uid))
    async def get_note(self, chat_id, name): row=await self._exec("SELECT content FROM notes WHERE chat_id=? AND name=?",(chat_id,name.lower()),fetch="one"); return row[0] if row else None
    async def del_note(self, chat_id, name): return await self._exec("DELETE FROM notes WHERE chat_id=? AND name=?",(chat_id,name.lower()))
    async def list_notes(self, chat_id): rows=await self._exec("SELECT name FROM notes WHERE chat_id=? ORDER BY name" ,(chat_id,),fetch="all"); return [r[0] for r in (rows or [])]
    # trusted
    async def trust(self, chat_id, user_id, by): await self._exec("INSERT OR IGNORE INTO trusted(chat_id,user_id,added_by) VALUES(?,?,?)",(chat_id,user_id,by))
    async def untrust(self, chat_id, user_id): await self._exec("DELETE FROM trusted WHERE chat_id=? AND user_id=?",(chat_id,user_id))
    async def is_trusted(self, chat_id, user_id): row=await self._exec("SELECT 1 FROM trusted WHERE chat_id=? AND user_id=?",(chat_id,user_id),fetch="one"); return bool(row)
    # global vault
    async def add_global_word(self, word, by): await self._exec("INSERT OR IGNORE INTO global_banned_words(word,added_by) VALUES(?,?)",(word.lower().strip(),by))
    async def remove_global_word(self, word): return await self._exec("DELETE FROM global_banned_words WHERE word=?",(word.lower().strip(),))
    async def list_global_words(self): rows=await self._exec("SELECT word FROM global_banned_words ORDER BY word",fetch="all"); return [r[0] for r in (rows or [])]
    # ── Global bans (Federation) ──
    async def add_gban(self, uid, reason, by): await self._exec("INSERT OR REPLACE INTO global_bans(user_id,reason,banned_by) VALUES(?,?,?)",(uid,reason,by))
    async def remove_gban(self, uid): await self._exec("DELETE FROM global_bans WHERE user_id=?",(uid,))
    async def is_gbanned(self, uid): row=await self._exec("SELECT 1 FROM global_bans WHERE user_id=?",(uid,),fetch="one"); return bool(row)
    async def list_gbans(self): rows=await self._exec("SELECT user_id, reason FROM global_bans ORDER BY user_id",fetch="all"); return rows or []
    # ── Mod logs (per-group, group owner sees only their group) ──
    async def get_mod_logs(self, chat_id, limit=20): rows=await self._exec("SELECT chat_id, actor_id, action, target_id, detail, timestamp FROM support_logs WHERE chat_id=? ORDER BY timestamp DESC LIMIT ?",(chat_id, limit),fetch="all"); return rows or []
    async def get_all_mod_logs(self, limit=50): rows=await self._exec("SELECT chat_id, actor_id, action, target_id, detail, timestamp FROM support_logs ORDER BY timestamp DESC LIMIT ?",(limit,),fetch="all"); return rows or []
    async def get_ban_logs(self, chat_id=None, limit=50):
        if chat_id:
            rows=await self._exec("SELECT chat_id, actor_id, action, target_id, detail, timestamp FROM support_logs WHERE chat_id=? AND (action LIKE 'BAN%' OR action LIKE 'MUTE%' OR action LIKE 'KICK%' OR action LIKE 'WARN%') ORDER BY timestamp DESC LIMIT ?",(chat_id,limit),fetch="all")
        else:
            rows=await self._exec("SELECT chat_id, actor_id, action, target_id, detail, timestamp FROM support_logs WHERE action LIKE 'BAN%' OR action LIKE 'MUTE%' OR action LIKE 'KICK%' OR action LIKE 'WARN%' ORDER BY timestamp DESC LIMIT ?",(limit,),fetch="all")
        return rows or []
    # ── Game ranking (global + per-group) ──
    async def record_game(self, chat_id, user_id, username, word, length, won, attempts):
        # Global leaderboard
        if won:
            await self.add_win(user_id, username)
        else:
            await self.add_played(user_id, username)
        # Per-group leaderboard
        await self._exec("INSERT INTO group_leaderboard(chat_id,user_id,username,wins,games_played) VALUES(?,?,?,1,1) ON CONFLICT(chat_id,user_id) DO UPDATE SET username=excluded.username, wins=wins+1, games_played=games_played+1",(chat_id,user_id,username)) if won else await self._exec("INSERT INTO group_leaderboard(chat_id,user_id,username,wins,games_played) VALUES(?,?,?,0,1) ON CONFLICT(chat_id,user_id) DO UPDATE SET username=excluded.username, games_played=games_played+1",(chat_id,user_id,username))
        # History
        await self._exec("INSERT INTO game_history(chat_id,user_id,username,word,length,won,attempts) VALUES(?,?,?,?,?,?,?)",(chat_id,user_id,username,word,length,1 if won else 0, attempts))

    async def get_group_top(self, chat_id, limit=10):
        rows=await self._exec("SELECT user_id, username, wins, games_played FROM group_leaderboard WHERE chat_id=? ORDER BY wins DESC, games_played ASC LIMIT ?",(chat_id,limit),fetch="all")
        return rows or []
    async def get_user_top_groups(self, user_id, limit=10):
        rows=await self._exec("SELECT chat_id, wins, games_played FROM group_leaderboard WHERE user_id=? ORDER BY wins DESC LIMIT ?",(user_id,limit),fetch="all")
        return rows or []
    async def get_user_game_stats(self, user_id):
        grow=await self._exec("SELECT username, wins, games_played FROM leaderboard WHERE user_id=?",(user_id,),fetch="one")
        if not grow: return None
        return {"username":grow[0], "wins":grow[1], "played":grow[2]}

    # ── Chatfight (message activity ranking) ──
    async def bump_chatfight(self, chat_id, user_id, username, fullname):
        await self._exec("INSERT INTO chatfight_scores(chat_id,user_id,username,fullname,msg_count,last_seen) VALUES(?,?,?,?,1,CURRENT_TIMESTAMP) ON CONFLICT(chat_id,user_id) DO UPDATE SET username=excluded.username, fullname=excluded.fullname, msg_count=msg_count+1, last_seen=CURRENT_TIMESTAMP",(chat_id,user_id,username,fullname))
        await self._exec("INSERT INTO arena_activity(chat_id,user_id,username,fullname,day,msg_count) VALUES(?,?,?,?,date('now'),1) ON CONFLICT(chat_id,user_id,day) DO UPDATE SET username=excluded.username, fullname=excluded.fullname, msg_count=msg_count+1",(chat_id,user_id,username,fullname))
    async def get_arena_top_period(self, chat_id, period="today", limit=15):
        # period: today | week (last 7 days incl. today) | month (last 30 days incl. today) | all (overall)
        if period=="all": return await self.get_chatfight_top(chat_id, limit)
        since = "date('now')" if period=="today" else ("date('now','-6 days')" if period=="week" else "date('now','-29 days')")
        rows=await self._exec(f"SELECT user_id, username, fullname, SUM(msg_count) AS total FROM arena_activity WHERE chat_id=? AND day>={since} GROUP BY user_id ORDER BY total DESC LIMIT ?",(chat_id,limit),fetch="all")
        return rows or []
    async def get_chatfight_top(self, chat_id, limit=15):
        rows=await self._exec("SELECT user_id, username, fullname, msg_count FROM chatfight_scores WHERE chat_id=? ORDER BY msg_count DESC LIMIT ?",(chat_id,limit),fetch="all")
        return rows or []
    async def get_user_chatfight(self, chat_id, user_id):
        row=await self._exec("SELECT msg_count FROM chatfight_scores WHERE chat_id=? AND user_id=?",(chat_id,user_id),fetch="one")
        return row[0] if row else 0
    # ── Group Arena aliases (chatfight -> arena) ──
    async def bump_arena(self, chat_id, user_id, username, fullname):
        return await self.bump_chatfight(chat_id, user_id, username, fullname)
    async def get_arena_top(self, chat_id, limit=15):
        return await self.get_chatfight_top(chat_id, limit)
    async def get_user_arena(self, chat_id, user_id):
        return await self.get_user_chatfight(chat_id, user_id)
    # ── Game attempts per group (default 25, admin configurable) ──
    async def get_max_attempts(self, chat_id):
        row=await self._exec("SELECT game_max_attempts FROM chat_settings WHERE chat_id=?",(chat_id,),fetch="one")
        if row and row[0] is not None:
            return int(row[0])
        return 25
    async def set_max_attempts(self, chat_id, n):
        await self.get_settings(chat_id)
        await self._exec("UPDATE chat_settings SET game_max_attempts=? WHERE chat_id=?",(int(n), chat_id))
    async def check_global(self, text):
        words=await self.list_global_words(); low=text.lower()
        for w in words:
            if w and w.lower() in low: return w
        return None
    # settings
    async def get_settings(self, chat_id):
        row=await self._exec("SELECT tos_protection, antilink, antispam, ocr_protection, captcha_enabled, lockwarns, cleanwelcome, cleanservice, welcome_on, goodbye_on, antiflood_on, flood_limit, flood_mode FROM chat_settings WHERE chat_id=?" ,(chat_id,),fetch="one")
        if row: return dict(zip(["tos_protection","antilink","antispam","ocr_protection","captcha_enabled","lockwarns","cleanwelcome","cleanservice","welcome_on","goodbye_on","antiflood_on","flood_limit","flood_mode"],row))
        await self._exec("INSERT OR IGNORE INTO chat_settings(chat_id) VALUES(?)",(chat_id,))
        return {"tos_protection":1,"antilink":1,"antispam":1,"ocr_protection":1,"captcha_enabled":1,"lockwarns":0,"cleanwelcome":0,"cleanservice":0,"welcome_on":1,"goodbye_on":0,"antiflood_on":1,"flood_limit":5,"flood_mode":"tmute 1h"}
    async def set_setting(self, chat_id, key, val):
        await self.get_settings(chat_id)
        if key in ["tos_protection","antilink","antispam","ocr_protection","captcha_enabled","lockwarns","cleanwelcome","cleanservice","welcome_on","goodbye_on","antiflood_on","flood_limit","tos_protection"]:
            await self._exec(f"UPDATE chat_settings SET {key}=? WHERE chat_id=?",(int(val) if isinstance(val,bool) else int(val) if key=="flood_limit" else val,chat_id))
        else:
            await self._exec(f"UPDATE chat_settings SET {key}=? WHERE chat_id=?",(val,chat_id))
    # active
    async def upsert_active(self, chat_id, user_id, username, fullname): await self._exec("INSERT INTO active_users(chat_id,user_id,username,fullname,last_seen) VALUES(?,?,?,?,CURRENT_TIMESTAMP) ON CONFLICT(chat_id,user_id) DO UPDATE SET username=excluded.username, fullname=excluded.fullname, last_seen=CURRENT_TIMESTAMP",(chat_id,user_id,username,fullname))
    async def get_active_users(self, chat_id, limit=200): rows=await self._exec("SELECT user_id, username, fullname FROM active_users WHERE chat_id=? ORDER BY last_seen DESC LIMIT ?",(chat_id,limit),fetch="all"); return rows or []
    # greetings with media
    async def set_welcome(self, chat_id, text, media_type=None, file_id=None): await self._exec("INSERT INTO greetings(chat_id,welcome_text,welcome_media_type,welcome_file_id) VALUES(?,?,?,?) ON CONFLICT(chat_id) DO UPDATE SET welcome_text=excluded.welcome_text, welcome_media_type=excluded.welcome_media_type, welcome_file_id=excluded.welcome_file_id",(chat_id,text,media_type,file_id))
    async def set_goodbye(self, chat_id, text, media_type=None, file_id=None): await self._exec("INSERT INTO greetings(chat_id,goodbye_text,goodbye_media_type,goodbye_file_id) VALUES(?,?,?,?) ON CONFLICT(chat_id) DO UPDATE SET goodbye_text=excluded.goodbye_text, goodbye_media_type=excluded.goodbye_media_type, goodbye_file_id=excluded.goodbye_file_id",(chat_id,text,media_type,file_id))
    async def get_greetings(self, chat_id):
        row=await self._exec("SELECT welcome_text, goodbye_text, welcome_on, goodbye_on, welcome_media_type, welcome_file_id, goodbye_media_type, goodbye_file_id FROM greetings WHERE chat_id=?" ,(chat_id,),fetch="one")
        if row: return row
        return ("Hello {fullname}! Welcome to {chatname}!", "Goodbye {fullname}!",1,0,None,None,None,None)
    # locks
    async def set_lock(self, chat_id, ltype, locked): await self._exec("INSERT INTO locks(chat_id,lock_type,locked) VALUES(?,?,?) ON CONFLICT(chat_id,lock_type) DO UPDATE SET locked=?",(chat_id,ltype,int(locked),int(locked)))
    async def is_locked(self, chat_id, ltype): row=await self._exec("SELECT locked FROM locks WHERE chat_id=? AND lock_type=?",(chat_id,ltype),fetch="one"); return bool(row[0]) if row else False
    async def list_locks(self, chat_id): rows=await self._exec("SELECT lock_type FROM locks WHERE chat_id=? AND locked=1" ,(chat_id,),fetch="all"); return [r[0] for r in (rows or [])]
    # allowlist/blocklist/disabled/connections
    async def add_allow(self, chat_id, item): await self._exec("INSERT OR IGNORE INTO allowlist(chat_id,item) VALUES(?,?)",(chat_id,item.lower()))
    async def rm_allow(self, chat_id, item): return await self._exec("DELETE FROM allowlist WHERE chat_id=? AND item=?",(chat_id,item.lower()))
    async def list_allow(self, chat_id): rows=await self._exec("SELECT item FROM allowlist WHERE chat_id=?" ,(chat_id,),fetch="all"); return [r[0] for r in (rows or [])]
    async def is_allowed(self, chat_id, text): items=await self.list_allow(chat_id); low=text.lower(); return any(it in low for it in items)
    async def add_blocklist(self, chat_id, word): await self._exec("INSERT OR IGNORE INTO blocklists(chat_id,word) VALUES(?,?)",(chat_id,word.lower()))
    async def rm_blocklist(self, chat_id, word): return await self._exec("DELETE FROM blocklists WHERE chat_id=? AND word=?",(chat_id,word.lower()))
    async def list_blocklist(self, chat_id): rows=await self._exec("SELECT word FROM blocklists WHERE chat_id=?" ,(chat_id,),fetch="all"); return [r[0] for r in (rows or [])]
    async def is_blocklisted(self, text, chat_id): rows=await self.list_blocklist(chat_id); low=text.lower(); return next((w for w in rows if w in low),None)
    async def disable_cmd(self, chat_id, cmd): await self._exec("INSERT OR IGNORE INTO disabled_commands(chat_id,command) VALUES(?,?)",(chat_id,cmd.lower()))
    async def enable_cmd(self, chat_id, cmd): return await self._exec("DELETE FROM disabled_commands WHERE chat_id=? AND command=?",(chat_id,cmd.lower()))
    async def is_disabled(self, chat_id, cmd): row=await self._exec("SELECT 1 FROM disabled_commands WHERE chat_id=? AND command=?",(chat_id,cmd.lower()),fetch="one"); return bool(row)
    async def list_disabled(self, chat_id): rows=await self._exec("SELECT command FROM disabled_commands WHERE chat_id=?" ,(chat_id,),fetch="all"); return [r[0] for r in (rows or [])]
    # connections MULTI-GROUP FIXED
    async def set_connection(self, user_id, chat_id, title=""): await self._exec("INSERT OR REPLACE INTO connections(user_id,chat_id,chat_title) VALUES(?,?,?)",(user_id,chat_id,title))
    async def get_connections(self, user_id): rows=await self._exec("SELECT chat_id, chat_title FROM connections WHERE user_id=? ORDER BY chat_id",(user_id,),fetch="all"); return rows or []
    async def get_connection(self, user_id): rows=await self.get_connections(user_id); return rows[0][0] if rows else None
    async def remove_connection(self, user_id, chat_id): await self._exec("DELETE FROM connections WHERE user_id=? AND chat_id=?",(user_id,chat_id))
    async def remove_all_connections(self, user_id): await self._exec("DELETE FROM connections WHERE user_id=?",(user_id,))
    # filters per-chat
    async def set_filter(self, chat_id, trigger, reply_text, media_type=None, file_id=None): await self._exec("INSERT OR REPLACE INTO filters(chat_id,trigger,reply_text,media_type,file_id) VALUES(?,?,?,?,?)",(chat_id,trigger.lower(),reply_text,media_type,file_id))
    async def get_filter(self, chat_id, trigger): row=await self._exec("SELECT reply_text, media_type, file_id FROM filters WHERE chat_id=? AND lower(trigger)=?",(chat_id,trigger.lower()),fetch="one"); return row
    async def list_filters(self, chat_id): rows=await self._exec("SELECT trigger FROM filters WHERE chat_id=? ORDER BY trigger" ,(chat_id,),fetch="all"); return [r[0] for r in (rows or [])]
    async def del_filter(self, chat_id, trigger): return await self._exec("DELETE FROM filters WHERE chat_id=? AND lower(trigger)=?",(chat_id,trigger.lower()))
    async def del_all_filters(self, chat_id): await self._exec("DELETE FROM filters WHERE chat_id=?",(chat_id,))
    async def get_filters_rows(self, chat_id): rows=await self._exec("SELECT trigger, reply_text, media_type, file_id FROM filters WHERE chat_id=?" ,(chat_id,),fetch="all"); return rows or []
    async def set_config(self, key, value): await self._exec("INSERT INTO bot_config(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=?",(key,value,value))
    async def get_config(self, key): row=await self._exec("SELECT value FROM bot_config WHERE key=?",(key,),fetch="one"); return row[0] if row else None
    async def log_support(self, chat_id, actor_id, action, target_id=None, detail=""): await self._exec("INSERT INTO support_logs(chat_id,actor_id,action,target_id,detail) VALUES(?,?,?,?,?)",(chat_id,actor_id,action,target_id,detail))
    # games with guesses_json
    async def start_game(self, chat_id, word, starter): await self._exec("INSERT INTO games(chat_id,word,length,starter_id,attempts,is_active,guesses_json,board_msg_id) VALUES(?,?,?,?,0,1,'[]',NULL) ON CONFLICT(chat_id) DO UPDATE SET word=excluded.word, length=excluded.length, starter_id=excluded.starter_id, attempts=0, is_active=1, guesses_json='[]', board_msg_id=NULL, started_at=CURRENT_TIMESTAMP",(chat_id,word.lower(),len(word),starter))
    async def get_game(self, chat_id): row=await self._exec("SELECT word,length,starter_id,attempts,guesses_json,board_msg_id FROM games WHERE chat_id=? AND is_active=1" ,(chat_id,),fetch="one"); return row
    async def bump_attempts(self, chat_id): await self._exec("UPDATE games SET attempts=attempts+1 WHERE chat_id=?",(chat_id,))
    async def set_guesses(self, chat_id, guesses_json): await self._exec("UPDATE games SET guesses_json=? WHERE chat_id=?",(guesses_json,chat_id))
    async def set_board_msg(self, chat_id, msg_id): await self._exec("UPDATE games SET board_msg_id=? WHERE chat_id=?",(msg_id,chat_id))
    async def stop_game(self, chat_id): await self._exec("UPDATE games SET is_active=0 WHERE chat_id=?",(chat_id,))
    async def add_win(self, uid, uname): await self._exec("INSERT INTO leaderboard(user_id,username,wins,games_played) VALUES(?,?,1,1) ON CONFLICT(user_id) DO UPDATE SET username=excluded.username, wins=wins+1, games_played=games_played+1",(uid,uname or str(uid)))
    async def add_played(self, uid, uname): await self._exec("INSERT INTO leaderboard(user_id,username,games_played) VALUES(?,?,1) ON CONFLICT(user_id) DO UPDATE SET username=excluded.username, games_played=games_played+1",(uid,uname or str(uid)))
    async def top_players(self, limit=10): rows=await self._exec("SELECT user_id,username,wins FROM leaderboard ORDER BY wins DESC LIMIT ?", (limit,),fetch="all"); return rows or []
db=Database(DB_PATH)

# ── Helpers ──
def esc(s): return html.escape(s or "",quote=False)
def mention_html(uid,name): return f'<a href="tg://user?id={uid}">{esc(name)}</a>'
def parse_duration(s):
    m=re.match(r"^\s*(\d+)\s*([smhdw])\s*$",s.strip(),re.I)
    if not m: return None
    n=int(m.group(1)); unit=m.group(2).lower()
    mul={"s":1,"m":60,"h":3600,"d":86400,"w":604800}
    return datetime.timedelta(seconds=n*mul[unit])
async def get_support_chat_id():
    if SUPPORT_CHAT_ID: return SUPPORT_CHAT_ID
    v=await db.get_config("SUPPORT_CHAT_ID")
    if v and v.lstrip("-").isdigit(): return int(v)
    return None
async def log_to_support(context, action_text:str, chat_id=None, actor_id=None, target_id=None, detail=""):
    try: await db.log_support(chat_id, actor_id, action_text, target_id, detail)
    except Exception: pass
    sup=await get_support_chat_id()
    if not sup: return
    try:
        chat_title=""
        if chat_id:
            try: c=await context.bot.get_chat(chat_id); chat_title=esc(c.title or str(c.id))
            except Exception: chat_title=str(chat_id)
        actor_txt=f"<code>{actor_id}</code>" if actor_id else "?"
        target_txt=f"<code>{target_id}</code>" if target_id else "-"
        now=datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        txt=f"🛡️ <b>Miss Sona Log | {esc(BRAND_NAME)}</b>\nChat: {chat_title} (<code>{chat_id}</code>)\nAction: {esc(action_text)}\nBy: {actor_txt}\nTarget: {target_txt}\nTime: {now}\nDetail: {esc(detail[:200])}"
        await context.bot.send_message(sup,txt,parse_mode=ParseMode.HTML)
    except Exception as e: log.debug("support log fail %s",e)

async def effective_chat_id(update,context) -> Optional[int]:
    chat=update.effective_chat
    if not chat: return None
    if chat.type=="private":
        uid=update.effective_user.id
        active=await db.get_config(f"active_conn_{uid}")
        if active and active.lstrip("-").isdigit(): return int(active)
        conns=await db.get_connections(uid)
        if conns: return conns[0][0]
        await update.effective_message.reply_text("🔌 Not connected. Go to a group where you're admin and send /connect, or use /connect <chat_id> in private.")
        return None
    return chat.id

get_effective_chat_id = effective_chat_id  # alias for prompt compatibility

async def is_admin(update, context, user_id=None):
    cid=await effective_chat_id(update,context)
    if not cid: return False
    uid=user_id or (update.effective_user.id if update.effective_user else None)
    if not uid: return False
    if OWNER_ID and uid==OWNER_ID: return True
    try:
        m=await context.bot.get_chat_member(cid, uid)
        return m.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
    except Exception: return False
async def is_owner(uid): return bool(OWNER_ID and uid==OWNER_ID)

async def resolve_target(update, context) -> Optional[Tuple[int,str]]:
    msg=update.effective_message
    if msg and msg.reply_to_message and msg.reply_to_message.from_user:
        u=msg.reply_to_message.from_user; return u.id, u.full_name
    entities = list(getattr(msg,"entities",None) or []) + list(getattr(msg,"caption_entities",None) or [])
    # Users picked from Telegram's mention keyboard arrive as text_mention entities (often no @username) — resolve them
    for e in entities:
        if getattr(e,"type",None)=="text_mention" and getattr(e,"user",None):
            u=e.user; return u.id, u.full_name or u.first_name
    # Legacy numeric mention markup (<@12345> / <@!12345>) — accept the raw ID
    text = getattr(msg, "text", None) or (getattr(msg, "caption", None) or "")
    legacy = re.search(r"<@!?(-?\d{4,})>", text)
    if legacy: return int(legacy.group(1)), f"user {legacy.group(1)}"
    # Build candidate tokens: the `mention` entity (typed @username) first, then the raw argument
    candidates = []
    for e in entities:
        if getattr(e,"type",None)=="mention":
            try:
                tok = text[e.offset:e.offset+e.length].lstrip("@").strip()
                if re.fullmatch(r"[A-Za-z0-9_]{3,32}", tok): candidates.append(tok)
            except Exception: pass
    if context.args:
        a = re.sub(r"^<@!?(-?\d+)>$", r"\1", context.args[0].lstrip("@").strip())  # pasted <@123> as the argument
        if a and a not in candidates: candidates.append(a)
    if not candidates: return None
    cid = await effective_chat_id(update, context)
    for arg in candidates:
        if arg.lstrip("-").isdigit(): return int(arg), f"user {arg}"
        arg_l = arg.lower()
        if cid:
            actives = await db.get_active_users(cid, 500)
            for a in actives:
                uid, uname, fname = (a[0], a[1], a[2])
                if uname and uname.lower() == arg_l: return uid, fname
            # typed names (display name) for users without @username — match cached full name exactly
            for a in actives:
                uid, uname, fname = (a[0], a[1], a[2])
                if fname and fname.lower() == arg_l: return uid, fname
    for arg in candidates:
        # last-resort: ask the platform (may fail for regular usernames — Telegram API limitation)
        try:
            ch = await context.bot.get_chat(f"@{arg}")
            if ch:
                try:
                    m = await context.bot.get_chat_member(cid, ch.id) if cid else None
                    if m: return m.user.id, m.user.full_name
                except Exception:
                    return ch.id, getattr(ch,"full_name",None) or arg
        except Exception: pass
    return None

def get_reason_from_args(update, context, default="Banned"):
    """Extract reason handling reply vs @username vs numeric ID."""
    if not context.args:
        return default
    msg=update.effective_message
    if msg and msg.reply_to_message and msg.reply_to_message.from_user:
        return " ".join(context.args) if context.args else default
    if len(context.args) <= 1:
        return default
    return " ".join(context.args[1:])

def get_mute_reason_and_until(update, context):
    if not context.args:
        return "Muted", None
    last = context.args[-1]
    dur = parse_duration(last)
    msg=update.effective_message
    replying = bool(msg and msg.reply_to_message and msg.reply_to_message.from_user)
    if dur:
        until = datetime.datetime.now(datetime.timezone.utc)+dur
        if replying:
            reason = " ".join(context.args[:-1]) if len(context.args)>1 else "Muted"
        else:
            reason = " ".join(context.args[1:-1]) if len(context.args)>2 else "Muted"
        if not reason or parse_duration(reason):
            reason="Muted"
        return reason, until
    if replying:
        return " ".join(context.args) if context.args else "Muted", None
    return " ".join(context.args[1:]) if len(context.args)>1 else "Muted", None

async def _send_html_or_plain(html_coro, plain_coro):
    """Stored (user/admin-authored) content may contain arbitrary '<'/'&'. Try Telegram HTML;
    if Telegram rejects the entities, resend as plain text so the message still delivers."""
    try:
        return await html_coro()
    except BadRequest:
        return await plain_coro()

def _strip_tags(s): return re.sub(r"<[^>]+>", "", s or "")

async def send_temp_notice(ctx, chat_id, text, ttl=ILLEGAL_NOTICE_TTL):
    try:
        m=await ctx.bot.send_message(chat_id,text,parse_mode=ParseMode.HTML)
        if ctx.job_queue: ctx.job_queue.run_once(lambda c: asyncio.create_task(_del(c,chat_id,m.message_id)), ttl)
        else: asyncio.create_task(_auto(ctx,chat_id,m.message_id,ttl))
    except Exception: pass
async def _del(ctx,chat_id,mid):
    try: await ctx.bot.delete_message(chat_id,mid)
    except Exception: pass
async def _auto(ctx,chat_id,mid,ttl):
    await asyncio.sleep(ttl)
    try: await ctx.bot.delete_message(chat_id,mid)
    except Exception: pass

_WELCOME_KEYS={"fullname","firstname","username","mention","id","chatname","count"}
def fill_welcome(template, user, chat, count=None):
    vals={"fullname":esc(user.full_name),"firstname":esc(user.first_name),"username":esc(user.username or user.full_name),"mention":mention_html(user.id,user.full_name),"id":user.id,"chatname":esc(chat.title or ""),"count":count or 0}
    try:
        return template.format(**vals)
    except (KeyError, IndexError, ValueError):
        # user-typed template with stray braces — replace known keys only, never crash
        out=template
        for k,v in vals.items():
            out=out.replace("{"+k+"}",str(v))
        return out

def admin_required(func):
    async def w(update,context,*a,**k):
        if not await is_admin(update,context):
            if update.effective_message: await update.effective_message.reply_text("🚫 Only admins.")
            return
        return await func(update,context,*a,**k)
    return w
def owner_required(func):
    async def w(update,context,*a,**k):
        uid=update.effective_user.id if update.effective_user else 0
        if not await is_owner(uid):
            if update.effective_message: await update.effective_message.reply_text("🔒 Owner-only.")
            return
        return await func(update,context,*a,**k)
    return w

# ── Permission helpers (Telegram admin rights) ──
PERM_HUMAN = {
    "can_restrict_members": "ban/restrict",
    "can_delete_messages": "delete messages",
    "can_pin_messages": "pin messages",
    "can_promote_members": "promote members",
    "can_change_info": "change group info",
    "can_invite_users": "invite users",
    "can_manage_chat": "manage chat",
}

async def is_group_owner(update, context):
    cid=await effective_chat_id(update,context)
    if not cid or not update.effective_user:
        return False
    if await is_owner(update.effective_user.id):
        return True
    try:
        m=await context.bot.get_chat_member(cid, update.effective_user.id)
        return m.status == ChatMemberStatus.OWNER
    except Exception:
        return False

async def has_perm(update, context, perm_attr: str) -> bool:
    if not update.effective_user:
        return False
    if await is_owner(update.effective_user.id):
        return True
    cid=await effective_chat_id(update,context)
    if not cid:
        return False
    try:
        m=await context.bot.get_chat_member(cid, update.effective_user.id)
        if m.status == ChatMemberStatus.OWNER:
            return True
        val = getattr(m, perm_attr, None)
        if val is True:
            return True
        return False
    except Exception as e:
        log.debug("has_perm check failed %s", e)
        return False

def perm_required(perm_attr: str):
    """Check specific Telegram admin right, with friendly owner-contact message."""
    human = PERM_HUMAN.get(perm_attr, perm_attr)
    def deco(func):
        async def w(update, context, *a, **k):
            if not await is_admin(update, context):
                if update.effective_message:
                    await update.effective_message.reply_text("🚫 Only admins can use this command.")
                return
            if not await has_perm(update, context, perm_attr):
                if update.effective_message:
                    await update.effective_message.reply_text(f"🚫 You don't have the power to do that ({human}). Please contact the group owner.")
                return
            return await func(update, context, *a, **k)
        return w
    return deco

def group_owner_required(func):
    async def w(update, context, *a, **k):
        if not await is_group_owner(update, context):
            if update.effective_message:
                await update.effective_message.reply_text("🔒 Group Owner only — please contact the group owner.")
            return
        return await func(update, context, *a, **k)
    return w

async def check_bypass(update,context):
    user=update.effective_user; chat=update.effective_chat
    if not user or not chat: return True
    if await is_owner(user.id): return True
    cid=await effective_chat_id(update,context)
    if not cid: return True
    try:
        m=await context.bot.get_chat_member(cid, user.id)
        if m.status in (ChatMemberStatus.ADMINISTRATOR,ChatMemberStatus.OWNER): return True
    except Exception: pass
    if chat.type!="private" and await db.is_trusted(chat.id, user.id): return True
    return False

# ── Moderation ──
@perm_required("can_restrict_members")
async def cmd_ban(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    tgt=await resolve_target(update,context)
    if not tgt: await update.effective_message.reply_text("Usage: Reply or /ban <@username|ID> [reason]"); return
    uid,name=tgt
    if OWNER_ID and uid==OWNER_ID: await update.effective_message.reply_text("Can't ban owner"); return
    if await is_admin(update,context,uid): await update.effective_message.reply_text("Can't ban admin"); return
    cmd=update.effective_message.text.split()[0].split("@")[0].lstrip("/").lower()
    reason=get_reason_from_args(update, context, "Banned")
    until=None
    if cmd=="tban" or (context.args and len(context.args)>=1 and parse_duration(context.args[-1])):
        dur=parse_duration(context.args[-1]) if context.args else None
        if dur:
            until=datetime.datetime.now(datetime.timezone.utc)+dur
            msg=update.effective_message
            if msg and msg.reply_to_message and msg.reply_to_message.from_user:
                reason=" ".join(context.args[:-1]) if len(context.args)>1 else "Temp ban"
            else:
                reason=" ".join(context.args[1:-1]) if len(context.args)>2 else "Temp ban"
            if not reason: reason="Temp ban"
    try:
        if until: await context.bot.ban_chat_member(cid,uid,until_date=until)
        else: await context.bot.ban_chat_member(cid,uid)
        await update.effective_message.reply_html(f"🔨 Banned {mention_html(uid,name)} <i>{esc(reason)}</i>")
        await log_to_support(context,f"BAN {uid} in {cid} reason:{reason}",cid,update.effective_user.id,uid,reason)
        if cmd in ("sban","tban"):
            try: await update.effective_message.delete()
            except Exception: pass
        elif cmd=="dban":
            try: await update.effective_message.reply_to_message.delete()
            except Exception: pass
    except Exception as e: await update.effective_message.reply_text(f"Ban failed: {e}")

@perm_required("can_restrict_members")
async def cmd_unban(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    tgt=await resolve_target(update,context)
    if not tgt: await update.effective_message.reply_text("Usage: Reply or /unban <@username|ID> — supports reply/@username/ID"); return
    uid,name=tgt
    try: await context.bot.unban_chat_member(cid,uid); await update.effective_message.reply_html(f"✅ Unbanned {mention_html(uid,name)}"); await log_to_support(context,f"UNBAN {uid}",cid,update.effective_user.id,uid)
    except Exception as e: await update.effective_message.reply_text(f"Unban failed: {e}")

@perm_required("can_restrict_members")
async def cmd_mute(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    tgt=await resolve_target(update,context)
    if not tgt: await update.effective_message.reply_text("Usage: Reply or /mute <@username|ID> [reason] [time like 1h] — supports reply/@username/ID"); return
    uid,name=tgt
    if await is_admin(update,context,uid): await update.effective_message.reply_text("Can't mute admin"); return
    reason,until=get_mute_reason_and_until(update,context)
    cmd=update.effective_message.text.split()[0].lstrip("/").lower().split("@")[0]
    try:
        await context.bot.restrict_chat_member(cid,uid,permissions=ChatPermissions(can_send_messages=False),until_date=until)
        await update.effective_message.reply_html(f"🔇 Muted {mention_html(uid,name)} <i>{esc(reason)}</i>")
        await log_to_support(context,f"MUTE {uid} in {cid} reason:{reason}",cid,update.effective_user.id,uid,reason)
        if cmd in ("smute","tmute"):
            try: await update.effective_message.delete()
            except Exception: pass
        elif cmd=="dmute":
            try: await update.effective_message.reply_to_message.delete()
            except Exception: pass
    except Exception as e: await update.effective_message.reply_text(f"Mute failed: {e}")

@perm_required("can_restrict_members")
async def cmd_unmute(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    tgt=await resolve_target(update,context)
    if not tgt: await update.effective_message.reply_text("Usage: Reply or /unmute <@username|ID> — supports reply/@username/ID"); return
    uid,name=tgt
    try: await context.bot.restrict_chat_member(cid,uid,permissions=ChatPermissions(can_send_messages=True,can_send_polls=True,can_send_other_messages=True,can_add_web_page_previews=True,can_send_audios=True,can_send_documents=True,can_send_photos=True,can_send_videos=True,can_send_voice_notes=True,can_send_video_notes=True)); await update.effective_message.reply_html(f"🔊 Unmuted {mention_html(uid,name)}"); await log_to_support(context,f"UNMUTE {uid}",cid,update.effective_user.id,uid)
    except Exception as e: await update.effective_message.reply_text(f"Unmute failed: {e}")

@perm_required("can_restrict_members")
async def cmd_kick(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    tgt=await resolve_target(update,context)
    if not tgt: await update.effective_message.reply_text("Usage: Reply or /kick <@username|ID> [reason] — supports reply/@username/ID"); return
    uid,name=tgt
    if await is_admin(update,context,uid): await update.effective_message.reply_text("Can't kick admin"); return
    reason=get_reason_from_args(update, context, "Kicked")
    try: await context.bot.ban_chat_member(cid,uid); await context.bot.unban_chat_member(cid,uid); await update.effective_message.reply_html(f"👢 Kicked {mention_html(uid,name)} <i>{esc(reason)}</i>"); await log_to_support(context,f"KICK {uid} in {cid} reason:{reason}",cid,update.effective_user.id,uid,reason)
    except Exception as e: await update.effective_message.reply_text(f"Kick failed: {e}")

@perm_required("can_promote_members")
async def cmd_promote(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    tgt=await resolve_target(update,context)
    if not tgt: await update.effective_message.reply_text("Usage: Reply or /promote <@username|ID> — supports reply/@username/ID"); return
    uid,name=tgt
    try: await context.bot.promote_chat_member(cid,uid,can_delete_messages=True,can_restrict_members=True,can_pin_messages=True); await update.effective_message.reply_html(f"⬆️ Promoted {mention_html(uid,name)}"); await log_to_support(context,f"PROMOTE {uid}",cid,update.effective_user.id,uid)
    except Exception as e: await update.effective_message.reply_text(f"Promote failed: {e}")

@perm_required("can_promote_members")
async def cmd_demote(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    tgt=await resolve_target(update,context)
    if not tgt: await update.effective_message.reply_text("Usage: Reply or /demote <@username|ID> — supports reply/@username/ID"); return
    uid,name=tgt
    try: await context.bot.promote_chat_member(cid,uid,can_delete_messages=False,can_restrict_members=False,can_pin_messages=False); await update.effective_message.reply_html(f"⬇️ Demoted {mention_html(uid,name)}"); await log_to_support(context,f"DEMOTE {uid}",cid,update.effective_user.id,uid)
    except Exception as e: await update.effective_message.reply_text(f"Demote failed: {e}")

@perm_required("can_restrict_members")
async def cmd_warn(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    tgt=await resolve_target(update,context)
    if not tgt: await update.effective_message.reply_text("Usage: Reply or /warn <@username|ID> [reason] — supports reply/@username/ID"); return
    uid,name=tgt
    if await is_admin(update,context,uid): await update.effective_message.reply_text("Can't warn admin"); return
    reason=get_reason_from_args(update, context, "No reason")
    count=await db.add_warn(cid,uid,reason)
    limit,mode=await db.get_warns_settings(cid)
    await update.effective_message.reply_html(f"⚠️ Warned {mention_html(uid,name)} ({count}/{limit}) <i>{esc(reason)}</i>")
    await log_to_support(context,f"WARN {uid} {count}/{limit} {reason}",cid,update.effective_user.id,uid,reason)
    if count>=limit:
        try:
            if mode in ("ban","tban"): await context.bot.ban_chat_member(cid,uid); await context.bot.send_message(cid,f"🚫 {mention_html(uid,name)} reached {limit} warns → <b>banned</b>",parse_mode=ParseMode.HTML)
            elif mode=="kick": await context.bot.ban_chat_member(cid,uid); await context.bot.unban_chat_member(cid,uid)
            elif mode in ("mute","tmute"): await context.bot.restrict_chat_member(cid,uid,permissions=ChatPermissions(can_send_messages=False))
            await db.reset_warns(cid,uid)
            await log_to_support(context,f"AUTO {mode} after warns {uid}",cid,update.effective_user.id,uid)
        except Exception as e: await update.effective_message.reply_text(f"Warn action failed: {e}")

async def cmd_warns(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    tgt=await resolve_target(update,context)
    if tgt: uid,name=tgt
    elif update.effective_message.reply_to_message and update.effective_message.reply_to_message.from_user: uid=update.effective_message.reply_to_message.from_user.id; name=update.effective_message.reply_to_message.from_user.full_name
    else: uid=update.effective_user.id; name=update.effective_user.full_name
    c=await db.get_warns(cid,uid); limit,_=await db.get_warns_settings(cid)
    await update.effective_message.reply_html(f"📋 {mention_html(uid,name)} has {c}/{limit} warns")

@perm_required("can_restrict_members")
async def cmd_rmwarn(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    tgt=await resolve_target(update,context)
    if not tgt: await update.effective_message.reply_text("Reply or /rmwarn <@username|ID>"); return
    uid,name=tgt; newc=await db.rm_warn(cid,uid); await update.effective_message.reply_html(f"✅ Removed warn for {mention_html(uid,name)} → {newc}")

@perm_required("can_restrict_members")
async def cmd_resetwarn(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    tgt=await resolve_target(update,context)
    if not tgt: await update.effective_message.reply_text("Usage: /resetwarn <@username|ID>"); return
    uid,name=tgt; await db.reset_warns(cid,uid); await update.effective_message.reply_html(f"✅ Reset warns for {mention_html(uid,name)}")

@perm_required("can_restrict_members")
async def cmd_resetallwarns(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    await db.reset_all_warns(cid); await update.effective_message.reply_text("✅ All warns reset")

async def cmd_warnings(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    limit,mode=await db.get_warns_settings(cid); await update.effective_message.reply_html(f"⚙️ Warn limit: <b>{limit}</b>\nWarn mode: <b>{esc(mode)}</b>")

@perm_required("can_restrict_members")
async def cmd_warnmode(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: _,mode=await db.get_warns_settings(cid); await update.effective_message.reply_html(f"Warn mode: {esc(mode)}"); return
    mode=context.args[0].lower()
    if mode not in ("ban","kick","mute","tban","tmute"): await update.effective_message.reply_text("Valid: ban/kick/mute/tban/tmute"); return
    await db.set_warn_mode(cid,mode); await update.effective_message.reply_text(f"Warn mode set to {mode}")

@perm_required("can_restrict_members")
async def cmd_warnlimit(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: limit,_=await db.get_warns_settings(cid); await update.effective_message.reply_text(f"Warn limit: {limit}"); return
    try: n=int(context.args[0]); await db.set_warn_limit(cid,n); await update.effective_message.reply_text(f"Warn limit set to {n}")
    except Exception: await update.effective_message.reply_text("Usage: /warnlimit 3")

async def cmd_adminlist(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    try:
        admins=await context.bot.get_chat_administrators(cid)
        txt="👮 <b>Admins:</b>\n"+"\n".join(f"• {mention_html(a.user.id,a.user.full_name)} — {a.status}" for a in admins)
        await update.effective_message.reply_html((txt))
    except Exception as e: await update.effective_message.reply_text(f"Failed: {e}")

async def cmd_admincache(update,context): await update.effective_message.reply_text("✅ Admin cache refreshed")

@admin_required
async def cmd_anonadmin(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: await update.effective_message.reply_text("Usage: /anonadmin on/off"); return
    val=1 if context.args[0].lower() in ("yes","on","true") else 0
    await db.set_setting(cid,"anonadmin",val); await update.effective_message.reply_text(f"Anon admin {'enabled' if val else 'disabled'}")

@perm_required("can_restrict_members")
async def cmd_approve(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    tgt=await resolve_target(update,context)
    if not tgt: await update.effective_message.reply_text("Usage: Reply or /approve <@username|ID> — supports reply/@username/ID"); return
    uid,name=tgt; await db.trust(cid,uid,update.effective_user.id); await update.effective_message.reply_html(f"✅ Approved {mention_html(uid,name)}"); await log_to_support(context,f"APPROVE {uid}",cid,update.effective_user.id,uid)

@perm_required("can_restrict_members")
async def cmd_unapprove(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    tgt=await resolve_target(update,context)
    if not tgt: await update.effective_message.reply_text("Reply or /unapprove <@username|ID>"); return
    uid,name=tgt; await db.untrust(cid,uid); await update.effective_message.reply_html(f"❌ Unapproved {mention_html(uid,name)}"); await log_to_support(context,f"UNAPPROVE {uid}",cid,update.effective_user.id,uid)

# ── Rules / Notes ──
async def cmd_rules(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    c=await db.get_rules(cid)
    if not c: await update.effective_message.reply_text("No rules. Use /setrules"); return
    if await db.get_privaterules(cid):
        try:
            await _send_html_or_plain(
                lambda: context.bot.send_message(update.effective_user.id,f"📜 <b>Rules for {esc(update.effective_chat.title or str(cid))}</b>:\n\n{c}",parse_mode=ParseMode.HTML),
                lambda: context.bot.send_message(update.effective_user.id,c))
            await update.effective_message.reply_text("Rules sent in private"); return
        except Exception: pass
    await _send_html_or_plain(lambda: update.effective_message.reply_html((c)),
                              lambda: update.effective_message.reply_text(_strip_tags(c)))

@perm_required("can_change_info")
async def cmd_setrules(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    txt=" ".join(context.args) if context.args else (update.effective_message.reply_to_message.text if update.effective_message.reply_to_message and update.effective_message.reply_to_message.text else "")
    if not txt: await update.effective_message.reply_text("Usage: /setrules <text>"); return
    await db.set_rules(cid,txt); await update.effective_message.reply_text("✅ Rules updated"); await log_to_support(context,"SET RULES",cid,update.effective_user.id)

@perm_required("can_change_info")
async def cmd_privaterules(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: await update.effective_message.reply_text(f"Private: {await db.get_privaterules(cid)}"); return
    val=context.args[0].lower() in ("yes","on","true"); await db.set_privaterules(cid,val); await update.effective_message.reply_text(f"Private rules {'on' if val else 'off'}")

@perm_required("can_change_info")
async def cmd_resetrules(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    await db.reset_rules(cid); await update.effective_message.reply_text("✅ Rules reset")

@perm_required("can_change_info")
async def cmd_setnote(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: await update.effective_message.reply_text("Usage: /setnote <name> <text>"); return
    name=context.args[0]
    if update.effective_message.reply_to_message and (update.effective_message.reply_to_message.text or update.effective_message.reply_to_message.caption):
        content=update.effective_message.reply_to_message.text or update.effective_message.reply_to_message.caption
    else:
        if len(context.args)<2: await update.effective_message.reply_text("Provide content or reply"); return
        content=" ".join(context.args[1:])
    await db.set_note(cid,name,content,update.effective_user.id); await update.effective_message.reply_html(f"💾 Note <code>#{esc(name.lower())}</code> saved")

async def cmd_getnote(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args:
        notes=await db.list_notes(cid)
        if not notes: await update.effective_message.reply_text("No notes. Use /setnote"); return
        await update.effective_message.reply_html("🗒 <b>Notes:</b>\n"+"\n".join(f"• <code>#{esc(n)}</code>" for n in notes)); return
    name=context.args[0].lstrip("#"); c=await db.get_note(cid,name)
    if not c: await update.effective_message.reply_text("Not found"); return
    await _send_html_or_plain(lambda: update.effective_message.reply_html((c)),
                              lambda: update.effective_message.reply_text(_strip_tags(c)))

@perm_required("can_change_info")
async def cmd_delnote(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: await update.effective_message.reply_text("Usage: /delnote <name>"); return
    name=context.args[0].lstrip("#"); cnt=await db.del_note(cid,name); await update.effective_message.reply_text("Deleted" if cnt else "Not found")

async def hashtag_note_handler(update,context):
    if not update.effective_message or not update.effective_message.text: return
    if update.effective_chat.type=="private": return
    m=re.match(r"^#(\w+)\b",update.effective_message.text.strip())
    if not m: return
    c=await db.get_note(update.effective_chat.id,m.group(1))
    if c: await _send_html_or_plain(lambda: update.effective_message.reply_html((c)),
                                    lambda: update.effective_message.reply_text(_strip_tags(c)))

@perm_required("can_restrict_members")
async def cmd_trust(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    tgt=await resolve_target(update,context)
    if not tgt: await update.effective_message.reply_text("Reply or /trust <@username|ID>"); return
    uid,name=tgt; await db.trust(cid,uid,update.effective_user.id); await update.effective_message.reply_html(f"✅ Trusted {mention_html(uid,name)}")

@perm_required("can_restrict_members")
async def cmd_untrust(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    tgt=await resolve_target(update,context)
    if not tgt: await update.effective_message.reply_text("Reply or /untrust <@username|ID>"); return
    uid,name=tgt; await db.untrust(cid,uid); await update.effective_message.reply_html(f"❌ Untrusted {mention_html(uid,name)}")

# ── Vault (Banned Words) — Group Owner per-group, Bot Owner global ──
async def cmd_addbanword(update,context):
    if not context.args: await update.effective_message.reply_text("Usage: /addbword <word>\nGroup Owner adds per-group, Bot Owner adds global"); return
    phrase=" ".join(context.args).lower().strip()
    uid=update.effective_user.id if update.effective_user else 0
    if await is_owner(uid):
        await db.add_global_word(phrase,uid)
        await update.effective_message.reply_html(f"🌐 Global vault: Added <code>{esc(phrase)}</code> — affects all groups")
        await log_to_support(context,f"ADD VAULT GLOBAL {phrase}",None,uid)
        return
    if await is_group_owner(update,context):
        cid=await effective_chat_id(update,context)
        if not cid: return
        await db.add_blocklist(cid, phrase)
        await update.effective_message.reply_html(f"🔒 Added to <b>Group</b> blocklist: <code>{esc(phrase)}</code> — only this group")
        await log_to_support(context,f"ADD BLOCKLIST {phrase}",cid,uid)
        return
    await update.effective_message.reply_text("🚫 Only Group Owner or Bot Owner can add banned words.\nGroup Owner manages per-group list; Bot Owner manages global vault.")

async def cmd_rmbanword(update,context):
    if not context.args: await update.effective_message.reply_text("Usage: /rmbword <word>"); return
    phrase=" ".join(context.args).lower().strip()
    uid=update.effective_user.id if update.effective_user else 0
    if await is_owner(uid):
        cnt=await db.remove_global_word(phrase)
        await update.effective_message.reply_text(f"🌐 Global vault: {'Removed' if cnt else 'Not found'}")
        return
    if await is_group_owner(update,context):
        cid=await effective_chat_id(update,context)
        if not cid: return
        cnt=await db.rm_blocklist(cid, phrase)
        await update.effective_message.reply_text(f"🔒 Group blocklist: {'Removed' if cnt else 'Not found'} — only this group")
        return
    await update.effective_message.reply_text("🚫 Only Group Owner or Bot Owner can remove banned words.")

async def cmd_listbanwords(update,context):
    uid=update.effective_user.id if update.effective_user else 0
    if await is_owner(uid):
        words=await db.list_global_words()
        if not words: await update.effective_message.reply_text("🌐 Global vault empty\nGroup owners manage per-group lists via /addbword in their group"); return
        txt="\n".join(f"• <code>{esc(w)}</code>" for w in words[:100])
        await update.effective_message.reply_html(f"🌐 <b>Global Vault ({len(words)}):</b>\n{txt}\n\n<i>Group Owner per-group lists are separate — run in group to see.</i>")
        return
    if await is_group_owner(update,context):
        cid=await effective_chat_id(update,context)
        if not cid: return
        words=await db.list_blocklist(cid)
        if not words: await update.effective_message.reply_text("🔒 This group's blocklist empty. Add with /addbword <word>"); return
        txt="\n".join(f"• <code>{esc(w)}</code>" for w in words[:100])
        await update.effective_message.reply_html(f"🔒 <b>Group Blocklist ({len(words)}) for this group:</b>\n{txt}\n\n<i>Only this group — other groups unaffected. Bot Owner vault is global.</i>")
        return
    await update.effective_message.reply_text("🔒 Only Group Owner can view this group's blocklist.\nBot Owner can view global vault in private.")

# ── Federation Ban (Group Owner) ──
@group_owner_required
async def cmd_fban(update,context):
    if not context.args and not (update.effective_message.reply_to_message and update.effective_message.reply_to_message.from_user):
        await update.effective_message.reply_text("Usage: /fban <@username|ID> [reason] or reply"); return
    tgt=await resolve_target(update,context)
    if not tgt: await update.effective_message.reply_text("User not found. Let them chat once or use reply/ID."); return
    uid, name=tgt
    if await is_owner(uid): await update.effective_message.reply_text("Can't fban owner"); return
    reason=get_reason_from_args(update, context, "Federation ban")
    await db.add_gban(uid, reason, update.effective_user.id)
    await update.effective_message.reply_html(f"🌐 <b>F-Banned</b> {mention_html(uid,name)} — <i>{esc(reason)}</i>\nApplied to all groups with Miss Sona.")
    await log_to_support(context,f"FBAN {uid} reason:{reason}",None,update.effective_user.id,uid,reason)

@group_owner_required
async def cmd_unfban(update,context):
    tgt=await resolve_target(update,context)
    if not tgt: await update.effective_message.reply_text("Usage: /unfban <@username|ID>"); return
    uid,name=tgt
    await db.remove_gban(uid)
    await update.effective_message.reply_html(f"✅ <b>Un-FBanned</b> {mention_html(uid,name)}")
    await log_to_support(context,f"UNFBAN {uid}",None,update.effective_user.id,uid)

@group_owner_required
async def cmd_listfbans(update,context):
    rows=await db.list_gbans()
    if not rows: await update.effective_message.reply_text("No federation bans."); return
    txt="\n".join(f"• <code>{uid}</code> — {esc(reason or '')}" for uid,reason in rows[:100])
    await update.effective_message.reply_html(f"🌐 <b>Federation Bans ({len(rows)}):</b>\n{txt}")

# ── Locks ──
@perm_required("can_delete_messages")
async def cmd_lock(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: await update.effective_message.reply_text("Usage: /lock <type>"); return
    for t in context.args:
        if t.lower() in LOCK_TYPES: await db.set_lock(cid,t.lower(),True)
    await update.effective_message.reply_text(f"🔒 Locked: {', '.join(context.args)}"); await log_to_support(context,f"LOCK {' '.join(context.args)}",cid,update.effective_user.id)

@perm_required("can_delete_messages")
async def cmd_unlock(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: await update.effective_message.reply_text("Usage: /unlock <type>"); return
    for t in context.args:
        if t.lower() in LOCK_TYPES: await db.set_lock(cid,t.lower(),False)
    await update.effective_message.reply_text(f"🔓 Unlocked: {', '.join(context.args)}")

@perm_required("can_delete_messages")
async def cmd_locks_panel(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    s=await db.get_settings(cid); locks=await db.list_locks(cid)
    kb=[
        [InlineKeyboardButton(f"{'✅' if await db.is_locked(cid,'url') else '❌'} Link",callback_data="toggle_lock_url"), InlineKeyboardButton(f"{'✅' if await db.is_locked(cid,'sticker') else '❌'} Sticker",callback_data="toggle_lock_sticker")],
        [InlineKeyboardButton(f"{'✅' if s['antispam'] else '❌'} AntiSpam",callback_data="toggle_antispam"), InlineKeyboardButton(f"{'✅' if s['ocr_protection'] else '❌'} OCR",callback_data="toggle_ocr_protection")],
        [InlineKeyboardButton(f"{'✅' if s['captcha_enabled'] else '❌'} CAPTCHA",callback_data="toggle_captcha_enabled"), InlineKeyboardButton("Close",callback_data="close_locks")]
    ]
    await update.effective_message.reply_html(f"🔐 <b>Locks — {esc(update.effective_chat.title or str(cid))}</b>\nLocked: {', '.join(locks) if locks else 'none'}",reply_markup=InlineKeyboardMarkup(kb))

async def cb_toggle_locks(update,context):
    q=update.callback_query
    if not q or not q.data: return
    if q.data=="close_locks":
        try: await q.answer()
        except Exception: pass
        try: await q.message.delete()
        except Exception: pass
        return
    if not await is_admin(update,context):
        try: await q.answer("Admins only",show_alert=True)
        except Exception: pass
        return
    cid=await effective_chat_id(update,context)
    if not cid:
        try: await q.answer()
        except Exception: pass
        return
    if q.data.startswith("toggle_lock_"):
        ltype=q.data.replace("toggle_lock_",""); cur=await db.is_locked(cid,ltype); await db.set_lock(cid,ltype,not cur)
    if q.data.startswith("toggle_"):
        key=q.data.replace("toggle_",""); cur=await db.get_settings(cid)
        if key in cur: await db.set_setting(cid,key,not bool(cur[key]))
    try: await q.answer()
    except Exception: pass

async def cmd_locktypes(update,context): await update.effective_message.reply_text("Lock types: "+", ".join(LOCK_TYPES))

async def cmd_lockwarns(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: s=await db.get_settings(cid); await update.effective_message.reply_text(f"lockwarns: {'on' if s['lockwarns'] else 'off'}"); return
    val=context.args[0].lower() in ("yes","on","true"); await db.set_setting(cid,"lockwarns",val); await update.effective_message.reply_text(f"lockwarns {'on' if val else 'off'}")

@perm_required("can_delete_messages")
async def cmd_allowlist(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: items=await db.list_allow(cid); await update.effective_message.reply_text("Allowlist: "+", ".join(items) if items else "Empty"); return
    for it in context.args: await db.add_allow(cid,it)
    await update.effective_message.reply_text("Added: "+", ".join(context.args))

@perm_required("can_delete_messages")
async def cmd_rmallowlist(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: await update.effective_message.reply_text("Usage: /rmallowlist <url>"); return
    for it in context.args: await db.rm_allow(cid,it)
    await update.effective_message.reply_text("Removed")

@perm_required("can_delete_messages")
async def cmd_rmallowlistall(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    await db._exec("DELETE FROM allowlist WHERE chat_id=?",(cid,)); await update.effective_message.reply_text("✅ Allowlist cleared")

@admin_required
async def cmd_whitelist(update,context): await cmd_allowlist(update,context)

@perm_required("can_delete_messages")
async def cmd_blocklist(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: items=await db.list_blocklist(cid); await update.effective_message.reply_text("Blocklist: "+", ".join(items) if items else "Empty"); return
    for w in context.args: await db.add_blocklist(cid,w)
    await update.effective_message.reply_text("Added to blocklist")

@perm_required("can_delete_messages")
async def cmd_rmblocklist(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: await update.effective_message.reply_text("Usage: /rmblocklist <word>"); return
    for w in context.args: await db.rm_blocklist(cid,w)
    await update.effective_message.reply_text("Removed")

@perm_required("can_delete_messages")
async def cmd_setflood(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: s=await db.get_settings(cid); await update.effective_message.reply_text(f"Flood limit: {s['flood_limit']}"); return
    try: n=int(context.args[0]); await db.set_setting(cid,"flood_limit",n); await update.effective_message.reply_text(f"Flood limit {n}")
    except Exception: await update.effective_message.reply_text("Usage: /setflood 5")

@perm_required("can_delete_messages")
async def cmd_setfloodmode(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: s=await db.get_settings(cid); await update.effective_message.reply_text(f"Flood mode: {s['flood_mode']}"); return
    mode=" ".join(context.args); await db.set_setting(cid,"flood_mode",mode); await update.effective_message.reply_text(f"Flood mode {mode}")

@perm_required("can_delete_messages")
async def cmd_tosprotection(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args:
        s=await db.get_settings(cid)
        on=bool(s.get("tos_protection",1))
        await update.effective_message.reply_html(f"🛡️ <b>TOS Protection:</b> <code>{'ON ✅' if on else 'OFF ❌'}</code>\nUse <code>/tos on</code> or <code>/tos off</code>\n\n<b>One unified TOS verification for text, images &amp; files:</b>\n• Keywords/TOS patterns (always on)\n• Text AI: Detoxify → {' → '.join(TOS_TEXT_MODELS)}\n• Image AI (NSFW/drugs/weapons/violence): {' → '.join(TOS_IMAGE_MODELS)}\n• OCR: {' → '.join(TOS_OCR_ENGINES)}\nAI/OCR layers activate when their open-source packages are installed; otherwise the keyword layer still protects the group.")
        return
    val=1 if context.args[0].lower() in ("on","yes","true","1","enable","enabled") else 0
    await db.set_setting(cid,"tos_protection", val)
    await update.effective_message.reply_text(f"🛡️ TOS Protection {'enabled ✅' if val else 'disabled ❌'} — {'AI will delete TOS-violating content.' if val else 'Only manual deletes.'}")
    await log_to_support(context,f"TOS {'ON' if val else 'OFF'}",cid,update.effective_user.id)

@perm_required("can_change_info")
async def cmd_cleanwelcome(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if context.args: val=context.args[0].lower() in ("yes","on","true"); await db.set_setting(cid,"cleanwelcome",val); await update.effective_message.reply_text(f"cleanwelcome {'on' if val else 'off'}")
    else: s=await db.get_settings(cid); await update.effective_message.reply_text(f"cleanwelcome: {s['cleanwelcome']}")

@perm_required("can_change_info")
async def cmd_cleanservice(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if context.args: val=context.args[0].lower() in ("yes","on","true"); await db.set_setting(cid,"cleanservice",val); await update.effective_message.reply_text(f"cleanservice {'on' if val else 'off'}")
    else: s=await db.get_settings(cid); await update.effective_message.reply_text(f"cleanservice: {s['cleanservice']}")

# ── Support Log Commands ──
async def cmd_support(update,context):
    sup=await get_support_chat_id()
    status=f"Log Channel: <code>{sup}</code>" if sup else "Log Channel: not set (env SUPPORT_CHAT_ID or /setlog)"
    await update.effective_message.reply_html(f"🆘 <b>Support — {esc(BRAND_NAME)}</b>\nLink: {esc(SUPPORT_LINK)}\n{status}\n\nAdmin actions are logged there.")

@admin_required
async def cmd_setlog(update,context):
    if not context.args: await update.effective_message.reply_text(f"Usage: /setlog <chat_id> e.g. -100123...\nCurrent: {await get_support_chat_id()}"); return
    val=context.args[0]
    if not val.lstrip("-").isdigit(): await update.effective_message.reply_text("Invalid ID"); return
    await db.set_config("SUPPORT_CHAT_ID",val); await update.effective_message.reply_html(f"✅ Log channel set to <code>{esc(val)}</code>")

# ── Mod Logs (Group Owner sees own group, Bot Owner sees all) ──
async def cmd_modlogs(update,context):
    cid=await effective_chat_id(update,context)
    uid=update.effective_user.id if update.effective_user else 0
    is_bot_owner=await is_owner(uid)
    if is_bot_owner:
        if context.args and context.args[0].lstrip("-").isdigit():
            target_cid=int(context.args[0])
            rows=await db.get_mod_logs(target_cid, 30)
            if not rows: await update.effective_message.reply_html(f"No logs for <code>{target_cid}</code>"); return
            lines=[f"📋 <b>Logs for <code>{target_cid}</code> (Bot Owner view):</b>"]
        elif context.args and context.args[0].lower()=="all":
            rows=await db.get_all_mod_logs(50)
            if not rows: await update.effective_message.reply_text("No logs yet"); return
            lines=[f"📋 <b>All Groups Logs (Bot Owner — {len(rows)}):</b>"]
        else:
            if cid:
                rows=await db.get_mod_logs(cid, 30)
                if not rows: await update.effective_message.reply_text("No logs for this group"); return
                lines=[f"📋 <b>Logs for <code>{cid}</code>:</b>"]
            else:
                rows=await db.get_all_mod_logs(50)
                if not rows: await update.effective_message.reply_text("No logs yet — use /logs <chat_id> or /logs all"); return
                lines=["📋 <b>All Logs (Bot Owner):</b>"]
    else:
        if not cid: await update.effective_message.reply_text("Run /logs in the group or connect via /connect"); return
        if not await is_group_owner(update,context) and not await is_admin(update,context):
            await update.effective_message.reply_text("🚫 Only Group Owner or admins can view logs for this group."); return
        rows=await db.get_mod_logs(cid, 30)
        if not rows: await update.effective_message.reply_text("No moderation logs for this group yet.\nBans/mutes/warns will appear here with reasons."); return
        lines=[f"📋 <b>Mod Logs for this group (<code>{cid}</code>):</b>\n<i>Only this group's data — other groups hidden. Bot Owner can see all.</i>"]

    for r in rows:
        rcid, actor, act, target, detail, ts = r
        time = str(ts or "")[:16]
        actor_txt = f"<code>{actor}</code>" if actor else "?"
        target_txt = f"<code>{target}</code>" if target else "-"
        detail_txt = esc((detail or "")[:60])
        chat_part = f" [{rcid}]" if is_bot_owner and rcid != cid else ""
        lines.append(f"• {time}{chat_part} {esc(act or '')} — by {actor_txt} → {target_txt} <i>{detail_txt}</i>")
        if len("\n".join(lines)) > 3500:
            lines.append("… and more")
            break
    await update.effective_message.reply_html("\n".join(lines))

async def cmd_banlogs(update,context):
    cid=await effective_chat_id(update,context)
    uid=update.effective_user.id if update.effective_user else 0
    is_bot_owner=await is_owner(uid)
    banlog_scope = cid
    if is_bot_owner and context.args and context.args[0].lstrip("-").isdigit():
        target_cid=int(context.args[0]); rows=await db.get_ban_logs(target_cid, 30); banlog_scope = target_cid
    elif is_bot_owner and context.args and context.args[0].lower()=="all":
        rows=await db.get_ban_logs(None, 50); banlog_scope = None
    else:
        if not cid: await update.effective_message.reply_text("Run in group or /connect"); return
        if not await is_group_owner(update,context) and not await is_admin(update,context):
            await update.effective_message.reply_text("🚫 Only Group Owner/admins can view ban logs."); return
        rows=await db.get_ban_logs(cid, 30)
    if not rows: await update.effective_message.reply_text("No ban/mute/kick/warn logs yet — reasons will appear here."); return
    title = "🌐 All Ban Logs (Bot Owner)" if (is_bot_owner and banlog_scope is None) else f"🔨 Ban Logs for <code>{banlog_scope or 'all'}</code>"
    lines=[f"{title} — <i>reasons noted</i>"]
    for r in rows:
        rcid, actor, act, target, detail, ts = r
        lines.append(f"• <code>{ts or ''}</code> {esc(act)} — <code>{target or '-'}</code> by <code>{actor or '?'}</code> <i>{esc((detail or '')[:50])}</i>")
        if len("\n".join(lines))>3500: break
    await update.effective_message.reply_html("\n".join(lines))

# ── FILTERS (per-chat media) ──
@perm_required("can_change_info")
async def cmd_addfilter(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: await update.effective_message.reply_text("Usage: /filter <trigger> [reply]  OR reply to media with /filter <trigger>"); return
    trigger=context.args[0].lower()
    reply_text=""; media_type=None; file_id=None
    if update.effective_message.reply_to_message:
        rep=update.effective_message.reply_to_message
        if rep.photo: media_type="photo"; file_id=rep.photo[-1].file_id; reply_text=rep.caption or (" ".join(context.args[1:]) if len(context.args)>1 else "")
        elif rep.video: media_type="video"; file_id=rep.video.file_id; reply_text=rep.caption or ""
        elif rep.document: media_type="document"; file_id=rep.document.file_id; reply_text=rep.caption or ""
        elif rep.sticker: media_type="sticker"; file_id=rep.sticker.file_id; reply_text=""
        elif rep.animation: media_type="animation"; file_id=rep.animation.file_id; reply_text=rep.caption or ""
        elif rep.text: media_type="text"; reply_text=rep.text
        if not reply_text and len(context.args)>1: reply_text=" ".join(context.args[1:])
    else:
        if len(context.args)<2: await update.effective_message.reply_text("Usage: /filter <trigger> <reply> or reply to media"); return
        reply_text=" ".join(context.args[1:]); media_type="text"
    await db.set_filter(cid, trigger, reply_text, media_type, file_id)
    await update.effective_message.reply_html(f"✅ Filter <code>{esc(trigger)}</code> saved for this group — will reply with {media_type or 'text'} when found.")
    await log_to_support(context,f"ADD FILTER {trigger} -> {media_type} in {cid}",cid,update.effective_user.id,detail=trigger)

@admin_required
async def cmd_filters_list(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    items=await db.list_filters(cid)
    if not items: await update.effective_message.reply_text("No filters in this group. Use /filter <trigger> <reply>"); return
    txt="🗒 <b>Filters in this group:</b>\n" + "\n".join(f"• <code>{esc(t)}</code>" for t in items)
    await update.effective_message.reply_html((txt))

@perm_required("can_change_info")
async def cmd_stopfilter(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: await update.effective_message.reply_text("Usage: /stop <trigger>"); return
    trig=context.args[0].lower(); cnt=await db.del_filter(cid,trig)
    await update.effective_message.reply_html(f"Removed filter <code>{esc(trig)}</code>" if cnt else f"Filter <code>{esc(trig)}</code> not found")
    await log_to_support(context,f"DEL FILTER {trig}",cid,update.effective_user.id)

@perm_required("can_change_info")
async def cmd_stopall(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    await db.del_all_filters(cid); await update.effective_message.reply_text("✅ All filters cleared for this group.")

async def handle_filters(update,context):
    if not update.effective_chat or update.effective_chat.type=="private": return
    msg=update.effective_message
    if not msg or (msg.text and msg.text.startswith("/")): return
    text=(msg.text or msg.caption or "").lower()
    if not text: return
    cid=update.effective_chat.id
    rows=await db.get_filters_rows(cid)
    for trig, reply_text, mtype, fid in rows or []:
        if trig and trig.lower() in text:
            async def _send_filter(plain=False):
                pm=None if plain else ParseMode.HTML
                if mtype=="photo": await context.bot.send_photo(cid, fid, caption=reply_text or None, parse_mode=pm)
                elif mtype=="video": await context.bot.send_video(cid, fid, caption=reply_text or None, parse_mode=pm)
                elif mtype=="document": await context.bot.send_document(cid, fid, caption=reply_text or None, parse_mode=pm)
                elif mtype=="sticker": await context.bot.send_sticker(cid, fid)
                elif mtype=="animation": await context.bot.send_animation(cid, fid, caption=reply_text or None, parse_mode=pm)
                else:
                    if reply_text:
                        if plain: await msg.reply_text(_strip_tags(reply_text))
                        else: await msg.reply_html(reply_text)
            try:
                await _send_filter(False)
            except BadRequest:
                try: await _send_filter(True)
                except Exception as e: log.debug("filter send err %s",e)
            except Exception as e: log.debug("filter send err %s",e)
            break

# ── Security handlers ──
async def do_illegal(update,context,reason=""):
    msg=update.effective_message; chat=update.effective_chat
    if not msg or not chat: return
    log.warning("ILLEGAL %s %s %s",chat.id,update.effective_user.id if update.effective_user else "?",reason)
    try: await msg.delete()
    except Exception:
        try: await context.bot.delete_message(chat.id,msg.message_id)
        except Exception: pass
    await send_temp_notice(context,chat.id,ILLEGAL_NOTICE)
    await log_to_support(context,f"ILLEGAL delete {reason} msg:{(msg.text or msg.caption or '')[:80]}",chat.id,update.effective_user.id if update.effective_user else None,None,reason)

_easyocr_reader=None
def _ocr_prepare(data:bytes):
    img=Image.open(io.BytesIO(data))
    if img.mode!="RGB": img=img.convert("RGB")
    max_dim=2000
    if max(img.size)>max_dim:
        ratio=max_dim/max(img.size); ns=(int(img.size[0]*ratio),int(img.size[1]*ratio))
        try: img=img.resize(ns, Image.Resampling.LANCZOS)
        except Exception: img=img.resize(ns, Image.LANCZOS)
    return img

def _ocr_tesseract_sync(data:bytes):
    try:
        return pytesseract.image_to_string(_ocr_prepare(data)) or ""
    except Exception as e: log.debug("Tesseract OCR err %s",e); return ""

def _ocr_easyocr_sync(data:bytes):
    global _easyocr_reader
    try:
        import easyocr
        if _easyocr_reader is None:
            _easyocr_reader=easyocr.Reader(["en"], gpu=False, verbose=False)
        import numpy as np
        img=_ocr_prepare(data)
        lines=_easyocr_reader.readtext(np.array(img), detail=0, paragraph=True)
        return "\n".join(str(x) for x in (lines or []))
    except Exception as e: log.debug("EasyOCR err %s",e); return ""

async def ocr_inspect(data:bytes):
    """TOS OCR — extracts text from image bytes with the configured open-source
    engines (TOS_OCR_ENGINES, default: Tesseract, then EasyOCR). First engine
    that returns text wins; returns "" if no engine is available/finds text."""
    if not PIL_AVAILABLE: return ""
    for engine in TOS_OCR_ENGINES:
        text=""
        if engine=="tesseract" and TESS_AVAILABLE:
            text=await asyncio.to_thread(_ocr_tesseract_sync, data)
        elif engine=="easyocr":
            text=await asyncio.to_thread(_ocr_easyocr_sync, data)
        if text and text.strip(): return text
    return ""

async def handle_security(update,context):
    msg=update.effective_message
    if not msg or update.effective_chat.type=="private": return
    if msg.text and msg.text.startswith("/"): return
    if not update.effective_user: return
    try:
        if await db.is_gbanned(update.effective_user.id):
            try: await msg.delete()
            except Exception: pass
            await send_temp_notice(context,update.effective_chat.id,"🚫 This user is federation-banned.")
            return
    except Exception: pass
    if await check_bypass(update,context): return
    chat_id=update.effective_chat.id; s=await db.get_settings(chat_id); text=msg.text or msg.caption or ""
    if not text: return
    if await db.is_allowed(chat_id,text): return
    m=await db.check_global(text)
    if m: await do_illegal(update,context,f"global:{m}"); return
    b=await db.is_blocklisted(text,chat_id)
    if b: await do_illegal(update,context,f"blocklist:{b}"); return
    low=text.lower()
    for bad in OCR_BLACKLIST:
        if bad.lower() in low: await do_illegal(update,context,f"blacklist:{bad}"); return
    if LINK_RE.search(text) and (await db.is_locked(chat_id,"url") or s["antilink"]):
        if not await db.is_allowed(chat_id,text):
            try: await msg.delete()
            except Exception: pass
            if s["lockwarns"]: await db.add_warn(chat_id,update.effective_user.id,"locked link")
            await send_temp_notice(context,chat_id,"🔗 Links not allowed")
            return
    if EMAIL_RE.search(text) and await db.is_locked(chat_id,"email"):
        try: await msg.delete()
        except Exception: pass
        await send_temp_notice(context,chat_id,"📧 Emails locked"); return
    if PHONE_RE.search(text) and await db.is_locked(chat_id,"phone"):
        try: await msg.delete()
        except Exception: pass
        await send_temp_notice(context,chat_id,"📞 Phones locked"); return
    forwarded = bool(getattr(msg, "forward_origin", None) or getattr(msg, "forward_from", None) or getattr(msg, "forward_from_chat", None))
    if forwarded and await db.is_locked(chat_id,"forward"):
        try: await msg.delete()
        except Exception: pass
        await send_temp_notice(context,chat_id,"🔁 Forwards locked"); return
    if SPAM_RE.search(text) and s["antispam"]:
        try: await msg.delete()
        except Exception: pass
        await send_temp_notice(context,chat_id,"🚫 Spam deleted"); return
    if s["antiflood_on"] and text:
        key=(chat_id,update.effective_user.id); now=asyncio.get_event_loop().time()
        lst=flood_tracker.get(key,[]); lst=[t for t in lst if now-t<10]; lst.append(now); flood_tracker[key]=lst
        if len(lst)>int(s["flood_limit"]):
            try: await msg.delete()
            except Exception: pass
            mode=str(s["flood_mode"]); mode_tokens=mode.split()
            mode_action=mode_tokens[0].lower() if mode_tokens else "tmute"
            if mode_action=="ban":
                try: await context.bot.ban_chat_member(chat_id,update.effective_user.id)
                except Exception: pass
            elif mode_action in ("mute","tmute"):
                dur=parse_duration(mode_tokens[-1]) if len(mode_tokens)>1 else None
                until=datetime.datetime.now(datetime.timezone.utc)+dur if dur else None
                try: await context.bot.restrict_chat_member(chat_id,update.effective_user.id,permissions=ChatPermissions(can_send_messages=False),until_date=until)
                except Exception: pass
            await send_temp_notice(context,chat_id,"🚨 Flood muted")
            flood_tracker[key]=[]

# ── File protection: OCR + AI image scan (NSFW / drugs / weapons / violence) + document text scan ──
IMAGE_AI_MODEL=TOS_IMAGE_MODELS[0] if TOS_IMAGE_MODELS else "Falconsai/nsfw_image_detection"
IMAGE_AI_THRESHOLD=TOS_IMAGE_THRESHOLD
_image_classifier=None
_image_classifier_lock=asyncio.Lock()
_image_warmed=False

async def _load_image_classifier():
    global _image_classifier, _image_warmed
    if _image_classifier is not None: return _image_classifier
    if _image_warmed: return None
    async with _image_classifier_lock:
        if _image_classifier is not None: return _image_classifier
        _image_warmed=True
        try:
            from transformers import pipeline
            for model in TOS_IMAGE_MODELS:
                try:
                    def _make(m=model):
                        return pipeline("image-classification", model=m, top_k=5)
                    _image_classifier=await asyncio.to_thread(_make)
                    log.info("File AI: Loaded image model %s", model)
                    return _image_classifier
                except Exception as e:
                    log.info("File AI: image model %s unavailable, trying next: %s", model, e)
        except Exception as e:
            log.info("File AI: transformers unavailable: %s", e)
        log.info("File AI: No image model available (install transformers + torch to enable AI NSFW/image detection), using OCR + TOS/keyword scan only")
        return None

def _score_image_sync(data: bytes, pipe):
    """Returns (reason, score, label) for NSFW / drugs / weapons / violence image labels, else (None, 0.0, None)."""
    if not PIL_AVAILABLE: return None, 0.0, None
    try:
        img=Image.open(io.BytesIO(data))
        if img.mode!="RGB": img=img.convert("RGB")
        out=pipe(img)
        if isinstance(out, dict): out=[out]
        label_map=(("nsfw","Adult/Sexual/NSFW"),("porn","Adult/Sexual/NSFW"),("hentai","Adult/Sexual/NSFW"),("sexy","Adult/Sexual/NSFW"),("sexual","Adult/Sexual/NSFW"),("erotic","Adult/Sexual/NSFW"),("nude","Adult/Sexual/NSFW"),("nudity","Adult/Sexual/NSFW"),
                   ("drug","Illegal Drugs/Weapons"),("cannabis","Illegal Drugs/Weapons"),("marijuana","Illegal Drugs/Weapons"),("cocaine","Illegal Drugs/Weapons"),("heroin","Illegal Drugs/Weapons"),
                   ("weapon","Illegal Drugs/Weapons"),("gun","Illegal Drugs/Weapons"),("rifle","Illegal Drugs/Weapons"),("pistol","Illegal Drugs/Weapons"),
                   ("violence","Violence/Threat"),("gore","Violence/Threat"),("blood","Violence/Threat"))
        for item in out or []:
            label=str(item.get("label","")).lower(); score=float(item.get("score",0.0))
            if score < IMAGE_AI_THRESHOLD: continue
            if label in ("normal","neutral","safe","drawings","clothed"): continue
            for key, cat in label_map:
                if key in label: return cat, score, label
        return None, 0.0, None
    except Exception as e:
        log.debug("image AI scoring failed: %s", e)
        return None, 0.0, None

async def _download_file(context, file_id, max_bytes=20*1024*1024):
    try: tg_file=await context.bot.get_file(file_id)
    except Exception: return None
    if tg_file.file_size and tg_file.file_size>max_bytes: return None
    try:
        bio=io.BytesIO(); await tg_file.download_to_memory(bio); return bio.getvalue()
    except Exception: return None

def _extract_document_text(data: bytes, mime: str, filename: str) -> str:
    name=(filename or "").lower(); mime=(mime or "").lower()
    try:
        if name.endswith(".pdf") or mime=="application/pdf":
            try:
                import fitz
                doc=fitz.open(stream=data, filetype="pdf")
                return "\n".join((page.get_text() or "") for page in doc)[:200000]
            except Exception: pass
            try:
                from pypdf import PdfReader
                reader=PdfReader(io.BytesIO(data))
                return "\n".join((p.extract_text() or "") for p in reader.pages)[:200000]
            except Exception: pass
            try:
                from PyPDF2 import PdfReader as PdfReader2
                reader=PdfReader2(io.BytesIO(data))
                return "\n".join((p.extract_text() or "") for p in reader.pages)[:200000]
            except Exception: return ""
        if mime.startswith("text/") or name.endswith((".txt",".md",".csv",".json",".log",".xml",".html")):
            return data[:200000].decode("utf-8", errors="ignore")
    except Exception: pass
    return ""

async def verify_tos_image(data: bytes):
    """Unified TOS image verification — one pipeline for photos, stickers and thumbnails:
    (1) open-source AI image models (NSFW / drugs / weapons / violence labels),
    (2) OCR (Tesseract/EasyOCR) -> unified TOS text verification of the extracted text.
    Returns (is_violation, reason, score, detail, ocr_text)."""
    pipe=await _load_image_classifier()
    if pipe is not None:
        reason, score, label = await asyncio.to_thread(_score_image_sync, data, pipe)
        if reason:
            return True, reason, float(score), f"ai-image:{label}={score:.2f}", ""
    extracted=await ocr_inspect(data)
    if extracted and extracted.strip():
        violated, reason, score, detail = await verify_tos_text(extracted)
        if violated:
            return True, reason, float(score), detail, extracted
    return False, None, 0.0, None, extracted or ""

async def verify_tos_document(data: bytes, mime: str, filename: str):
    """Unified TOS document verification: extract text (PDF/text), then the same
    unified TOS text verification used for messages. Returns (..., extracted_text)."""
    extracted=_extract_document_text(data, mime, filename)
    if not extracted or not extracted.strip():
        return False, None, 0.0, None, extracted or ""
    violated, reason, score, detail = await verify_tos_text(extracted)
    return violated, reason, float(score or 0.0), detail, extracted

async def _delete_file_violation(update, context, reason, detail=""):
    msg=update.effective_message; chat=update.effective_chat
    try: await msg.delete()
    except Exception:
        try: await context.bot.delete_message(chat.id, msg.message_id)
        except Exception: pass
    await send_tos_notice(context, chat.id, reason)
    await log_to_support(context, f"TOS FILE DELETE — {reason}", chat.id, update.effective_user.id if update.effective_user else None, detail=(detail or "")[:200])

async def handle_photo(update,context):
    """File protection — scans ALL files: photos, image documents, stickers, video/animation
    thumbnails (OCR + AI image detection) and document files (extracted text), plus captions
    and file names. Violations (TOS / NSFW / drugs / weapons / blacklisted / global vault) are
    deleted with the TOS notice. Also covers copyrighted/illegal text found by OCR/extraction."""
    msg=update.effective_message
    if not msg or update.effective_chat.type=="private": return
    if await check_bypass(update,context): return
    s=await db.get_settings(update.effective_chat.id)
    if not s["ocr_protection"]: return
    if (msg.photo or (msg.document and msg.document.mime_type and msg.document.mime_type.startswith("image/"))) and (await db.is_locked(update.effective_chat.id,"photo") or await db.is_locked(update.effective_chat.id,"document")):
        try: await msg.delete()
        except Exception: pass
        await send_temp_notice(context,update.effective_chat.id,"🖼️ Media locked"); return

    # 1) Caption + file name scan (every file type)
    doc = msg.document or msg.video or msg.audio or msg.animation or msg.voice
    file_name = getattr(doc, "file_name", None) or ""
    meta_text = " ".join(t for t in [msg.caption or "", file_name] if t).strip()
    if meta_text:
        violated, reason, score, detail = await verify_tos_text(meta_text)
        if violated:
            await _delete_file_violation(update, context, reason, meta_text); return
        m=await db.check_global(meta_text.lower())
        if m: await do_illegal(update,context,f"file-meta:{m}"); return
        for bad in OCR_BLACKLIST:
            if bad.lower() in meta_text.lower(): await do_illegal(update,context,f"file-meta:{bad}"); return

    # 2) Pick downloadable content: the image itself, a thumbnail, or the document file
    image_file_id=None; document_file_id=None
    if msg.photo:
        image_file_id=msg.photo[-1].file_id
    elif msg.document and msg.document.mime_type and msg.document.mime_type.startswith("image/"):
        image_file_id=msg.document.file_id
    elif msg.document:
        document_file_id=msg.document.file_id
    elif msg.sticker and not (msg.sticker.is_animated or msg.sticker.is_video):
        image_file_id=msg.sticker.file_id
    if image_file_id is None and document_file_id is None:
        thumb=None
        for obj in (msg.video, msg.animation, msg.document, msg.sticker, msg.video_note, msg.audio):
            if obj is not None:
                thumb=getattr(obj, "thumbnail", None) or getattr(obj, "thumb", None)
                if thumb: break
        if thumb: image_file_id=thumb.file_id

    # 3a) Document files: extract text (PDF/text) and scan it like message text
    if document_file_id:
        data=await _download_file(context, document_file_id)
        if not data: return
        violated, reason, score, detail, extracted = await verify_tos_document(data, getattr(msg.document,"mime_type",""), file_name)
        if not extracted.strip(): return
        if violated:
            await _delete_file_violation(update, context, reason, extracted); return
        m=await db.check_global(extracted.lower())
        if m: await do_illegal(update,context,f"file:{m}"); return
        for bad in OCR_BLACKLIST:
            if bad.lower() in extracted.lower(): await do_illegal(update,context,f"file:{bad}"); return
        return

    if not image_file_id: return
    data=await _download_file(context, image_file_id)
    if not data: return

    # 3b) Images: unified TOS image verification — AI visual detection
    # (NSFW / drugs / weapons / violence), then OCR -> TOS text verification
    violated, reason, score, detail, extracted = await verify_tos_image(data)
    if violated:
        await _delete_file_violation(update, context, reason, extracted or detail or ""); return
    if not extracted.strip(): return
    low=extracted.lower()
    m=await db.check_global(low)
    if m: await do_illegal(update,context,f"ocr:{m}"); return
    for bad in OCR_BLACKLIST:
        if bad.lower() in low: await do_illegal(update,context,f"ocr:{bad}"); return

SERVICE_MSG_ATTRS=("new_chat_members","left_chat_member","new_chat_title","new_chat_photo","delete_chat_photo","group_chat_created","supergroup_chat_created","channel_chat_created","migrate_from_chat_id","migrate_to_chat_id","pinned_message","proximity_alert_triggered","video_chat_started","video_chat_ended","video_chat_scheduled","video_chat_participants_invited","boost_added","message_auto_delete_timer_changed")
def _is_service_message(msg) -> bool:
    return any(getattr(msg, a, None) for a in SERVICE_MSG_ATTRS)

async def handle_unverified(update, context):
    """Captcha gate — an unverified member's messages are hidden until they verify.
    Deletes the (non-command) message and tags the user with a Verify button (throttled to 1 tag/min).
    Commands are NOT gated — /start, /help etc. still work so a stuck member can see what to do.
    Runs before every other handler (group -3); stops the chain for that message."""
    msg=update.effective_message; chat=update.effective_chat; user=update.effective_user
    if not msg or not chat or not user: return
    if chat.type=="private": return
    if user.is_bot: return
    if _is_service_message(msg): return
    key=(chat.id, user.id)
    if key not in pending_captcha: return
    try:
        await msg.delete()
    except Exception:
        try: await context.bot.delete_message(chat.id, msg.message_id)
        except Exception: return
    now=time.time()
    last=unverified_notice_ts.get(key)
    if last is None or now-last >= UNVERIFIED_NOTICE_TTL:
        unverified_notice_ts[key]=now
        kb=InlineKeyboardMarkup([[InlineKeyboardButton("✅ Verify You Are Human", callback_data=f"captcha_{user.id}")]])
        try:
            await context.bot.send_message(chat.id, f"👋 {mention_html(user.id, user.full_name)} your message was hidden — tap <b>Verify You Are Human</b> below to unlock the group.", parse_mode=ParseMode.HTML, reply_markup=kb)
        except Exception: pass
    raise ApplicationHandlerStop

# ── Activity + Greetings + CAPTCHA ──
async def track_activity(update,context):
    if not update.effective_chat or not update.effective_user or update.effective_user.is_bot: return
    if update.effective_chat.type=="private": return
    try: await db.upsert_active(update.effective_chat.id,update.effective_user.id,update.effective_user.username,update.effective_user.full_name)
    except Exception as e: log.debug("upsert_active fail %s",e)
    try: await db.bump_chatfight(update.effective_chat.id,update.effective_user.id,update.effective_user.username,update.effective_user.full_name)
    except Exception as e: log.debug("bump_chatfight fail %s",e)
    if update.effective_message and (update.effective_message.new_chat_members or update.effective_message.left_chat_member):
        try:
            s=await db.get_settings(update.effective_chat.id)
            if s["cleanservice"]:
                try: await update.effective_message.delete()
                except Exception: pass
        except Exception as e: log.debug("cleanservice fail %s",e)

async def greet_new_members(update,context):
    msg=update.effective_message; chat=update.effective_chat
    if not msg or not msg.new_chat_members or chat.type=="private": return
    s=await db.get_settings(chat.id)
    wtext,gtext,won,gon,wmtype,wfid,gmtype,gfid=await db.get_greetings(chat.id)
    for member in msg.new_chat_members:
        if member.is_bot: continue
        # Federation ban enforcement: Miss Sona-wide
        try:
            if await db.is_gbanned(member.id):
                try:
                    await context.bot.ban_chat_member(chat.id,member.id)
                    await log_to_support(context,f"FBAN ENFORCE kick {member.id}",chat.id,member.id)
                except Exception: pass
                continue
        except Exception: pass
        if won and s["welcome_on"]:
            try:
                cnt=await context.bot.get_chat_member_count(chat.id)
                fill=fill_welcome(wtext,member,chat,cnt)
                if wmtype=="photo" and wfid:
                    sent=await _send_html_or_plain(
                        lambda: context.bot.send_photo(chat.id, wfid, caption=(fill), parse_mode=ParseMode.HTML),
                        lambda: context.bot.send_photo(chat.id, wfid, caption=_strip_tags(fill)))
                else:
                    sent=await _send_html_or_plain(lambda: msg.reply_html((fill)),
                                                    lambda: msg.reply_text(_strip_tags(fill)))
                if s["cleanwelcome"] and sent:
                    old=await db._exec("SELECT welcome_clean_msg_id FROM chat_settings WHERE chat_id=?",(chat.id,),fetch="one")
                    if old and old[0]:
                        try: await context.bot.delete_message(chat.id, old[0])
                        except Exception: pass
                    await db._exec("UPDATE chat_settings SET welcome_clean_msg_id=? WHERE chat_id=?",(sent.message_id,chat.id))
                await log_to_support(context,f"JOIN {member.id} {member.full_name}",chat.id,member.id)
            except Exception as e: log.debug("welcome err %s",e)
        if not s["captcha_enabled"]: continue
        muted=True
        try:
            await context.bot.restrict_chat_member(chat.id,member.id,permissions=ChatPermissions(can_send_messages=False,can_send_polls=False,can_send_other_messages=False,can_add_web_page_previews=False,can_send_audios=False,can_send_documents=False,can_send_photos=False,can_send_videos=False,can_send_voice_notes=False,can_send_video_notes=False))
        except Exception as e: muted=False; log.debug("captcha restrict failed (gate still active): %s",e)
        kb=InlineKeyboardMarkup([[InlineKeyboardButton("✅ Verify You Are Human",callback_data=f"captcha_{member.id}")]])
        try: sent2=await msg.reply_html(f"👋 Welcome {mention_html(member.id,member.full_name)}! Tap <b>Verify You Are Human</b> — your messages stay hidden until you do.",reply_markup=kb)
        except Exception as e: sent2=None; log.debug("captcha prompt failed: %s",e)
        if not muted and sent2 is None: continue
        async def captcha_job(ctx):
            data=ctx.job.data if ctx.job else {}
            c_id=data.get("chat_id",chat.id); u_id=data.get("user_id",member.id)
            # Never kick: the member stays muted and their messages stay hidden
            # until they tap Verify. One tagged reminder at timeout.
            try:
                if (c_id,u_id) in pending_captcha:
                    try:
                        await ctx.bot.send_message(c_id,f"⏰ {mention_html(u_id,member.full_name)} you have not verified yet — tap the button below. Your messages stay hidden until you do.", parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✅ Verify You Are Human", callback_data=f"captcha_{u_id}")]]))
                        await log_to_support(ctx,f"CAPTCHA TIMEOUT remind {u_id}",c_id,u_id)
                    except Exception: pass
            except Exception: pass
        if context.job_queue:
            job=context.job_queue.run_once(captcha_job,CAPTCHA_TIMEOUT,data={"chat_id":chat.id,"user_id":member.id,"msg_id":(sent2.message_id if sent2 else None)},name=f"captcha_{chat.id}_{member.id}")
            pending_captcha[(chat.id,member.id)]=job
        else:
            async def _fallback():
                await asyncio.sleep(CAPTCHA_TIMEOUT)
                if (chat.id,member.id) in pending_captcha:
                    try:
                        await context.bot.send_message(chat.id,f"⏰ {mention_html(member.id,member.full_name)} you have not verified yet — tap the button below. Your messages stay hidden until you do.", parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✅ Verify You Are Human", callback_data=f"captcha_{member.id}")]]))
                        await log_to_support(context,f"CAPTCHA TIMEOUT remind {member.id}",chat.id,member.id)
                    except Exception: pass
            task=asyncio.create_task(_fallback()); pending_captcha[(chat.id,member.id)]=task

async def cb_captcha(update,context):
    q=update.callback_query
    if not q or not q.data.startswith("captcha_"): return
    try: target=int(q.data.split("_")[1])
    except Exception: await q.answer("Invalid",show_alert=True); return
    if update.effective_user.id!=target: await q.answer("Not for you — only new member",show_alert=True); return
    try: await context.bot.restrict_chat_member(update.effective_chat.id,target,permissions=ChatPermissions(can_send_messages=True,can_send_polls=True,can_send_other_messages=True,can_add_web_page_previews=True,can_send_audios=True,can_send_documents=True,can_send_photos=True,can_send_videos=True,can_send_voice_notes=True,can_send_video_notes=True))
    except Exception as e: await q.answer(f"Failed {e}",show_alert=True); return
    key=(update.effective_chat.id,target); unverified_notice_ts.pop(key,None); job=pending_captcha.pop(key,None)
    if job:
        try:
            if hasattr(job,"schedule_removal"): job.schedule_removal()
            else: job.cancel()
        except Exception: pass
    try: await q.edit_message_text(f"✅ Verified — welcome {esc(update.effective_user.full_name)}!")
    except Exception:
        try: await q.answer("Verified!")
        except Exception: pass

@perm_required("can_change_info")
async def cmd_setwelcome(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    reply=update.effective_message.reply_to_message
    text=" ".join(context.args) if context.args else ""
    media_type=None; file_id=None
    if reply:
        if reply.photo: media_type="photo"; file_id=reply.photo[-1].file_id; text=reply.caption or text
        elif reply.video: media_type="video"; file_id=reply.video.file_id; text=reply.caption or text
        elif reply.document: media_type="document"; file_id=reply.document.file_id; text=reply.caption or text
        elif reply.text: text=reply.text
    if not text and not file_id: await update.effective_message.reply_text("Usage: /setwelcome <text> — or reply to media with /setwelcome"); return
    await db.set_welcome(cid,text,media_type,file_id); await update.effective_message.reply_text("✅ Welcome updated — per-chat custom media saved"); await log_to_support(context,"SET WELCOME",cid,update.effective_user.id,detail=text[:80])

@perm_required("can_change_info")
async def cmd_resetwelcome(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    await db.set_welcome(cid,"Hello {fullname}! Welcome to {chatname}!",None,None); await update.effective_message.reply_text("✅ Welcome reset")

@perm_required("can_change_info")
async def cmd_setgoodbye(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    text=" ".join(context.args) if context.args else ""
    if not text: await update.effective_message.reply_text("Usage: /setgoodbye <text>"); return
    await db.set_goodbye(cid,text); await update.effective_message.reply_text("✅ Goodbye updated")

@perm_required("can_change_info")
async def cmd_resetgoodbye(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    await db.set_goodbye(cid,"Goodbye {fullname}!"); await update.effective_message.reply_text("✅ Goodbye reset")

@perm_required("can_change_info")
async def cmd_welcome(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: s=await db.get_settings(cid); await update.effective_message.reply_text(f"welcome: {'on' if s['welcome_on'] else 'off'}"); return
    val=context.args[0].lower() in ("yes","on","true"); await db.set_setting(cid,"welcome_on",val); await update.effective_message.reply_text(f"welcome {'on' if val else 'off'}")

@perm_required("can_change_info")
async def cmd_goodbye(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: s=await db.get_settings(cid); await update.effective_message.reply_text(f"goodbye: {'on' if s['goodbye_on'] else 'off'}"); return
    val=context.args[0].lower() in ("yes","on","true"); await db.set_setting(cid,"goodbye_on",val); await update.effective_message.reply_text(f"goodbye {'on' if val else 'off'}")

async def greet_left_members(update,context):
    msg=update.effective_message; chat=update.effective_chat
    if not msg or not msg.left_chat_member or chat.type=="private": return
    member=msg.left_chat_member
    if member.is_bot: return
    s=await db.get_settings(chat.id)
    wtext,gtext,won,gon,wmtype,wfid,gmtype,gfid=await db.get_greetings(chat.id)
    if gon and s["goodbye_on"]:
        try:
            fill=fill_welcome(gtext,member,chat)
            if gmtype=="photo" and gfid:
                await _send_html_or_plain(
                    lambda: context.bot.send_photo(chat.id, gfid, caption=(fill), parse_mode=ParseMode.HTML),
                    lambda: context.bot.send_photo(chat.id, gfid, caption=_strip_tags(fill)))
            else:
                await _send_html_or_plain(lambda: msg.reply_html((fill)),
                                          lambda: msg.reply_text(_strip_tags(fill)))
        except Exception as e: log.debug("goodbye err %s",e)

# ── Disable/Enable guard ──
DISABLE_GUARD_EXEMPT={"enable","disable","start","help"}
async def _disable_guard_impl(update,context,func):
    msg=getattr(update,"effective_message",None)
    chat=getattr(update,"effective_chat",None)
    if msg and msg.text and chat:
        cmd=msg.text.split()[0].split("@")[0].lstrip("/").lower()
        if cmd and cmd not in DISABLE_GUARD_EXEMPT:
            try:
                if await db.is_disabled(chat.id, cmd):
                    return
            except Exception as e: log.debug("disable check fail %s",e)
    return await func(update,context)

def disable_guard(func):
    async def w(update,context,*a,**k):
        return await _disable_guard_impl(update,context,lambda u,c: func(u,c,*a,**k))
    return w

@perm_required("can_manage_chat")
async def cmd_disable(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args:
        items=await db.list_disabled(cid)
        await update.effective_message.reply_text("Disabled commands: "+", ".join("/"+i for i in items) if items else "None disabled. Use /disable <command>"); return
    for c in context.args:
        c=c.lstrip("/").lower()
        if c in DISABLE_GUARD_EXEMPT: await update.effective_message.reply_text(f"/{c} cannot be disabled"); continue
        await db.disable_cmd(cid,c)
    await update.effective_message.reply_text(f"🚫 Disabled: {', '.join(a.lstrip('/').lower() for a in context.args)}")

@perm_required("can_manage_chat")
async def cmd_enable(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: await update.effective_message.reply_text("Usage: /enable <command>"); return
    for c in context.args:
        await db.enable_cmd(cid,c.lstrip("/").lower())
    await update.effective_message.reply_text(f"✅ Enabled: {', '.join(a.lstrip('/').lower() for a in context.args)}")

# ── Shadow Reply (delete trigger FIRST, republish as bot) ──
@perm_required("can_change_info")
async def cmd_shadowreply(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: await update.effective_message.reply_text("Usage: /shadowreply <trigger> <reply> — or reply to media/text with /shadowreply <trigger>"); return
    trigger=context.args[0].lower().strip()
    reply_text=""; media_type=None; file_id=None
    rep=update.effective_message.reply_to_message
    if rep:
        if rep.photo: media_type="photo"; file_id=rep.photo[-1].file_id; reply_text=rep.caption or (" ".join(context.args[1:]) if len(context.args)>1 else "")
        elif rep.video: media_type="video"; file_id=rep.video.file_id; reply_text=rep.caption or ""
        elif rep.document: media_type="document"; file_id=rep.document.file_id; reply_text=rep.caption or ""
        elif rep.sticker: media_type="sticker"; file_id=rep.sticker.file_id; reply_text=""
        elif rep.animation: media_type="animation"; file_id=rep.animation.file_id; reply_text=rep.caption or ""
        elif rep.text: media_type="text"; reply_text=rep.text
        if not reply_text and len(context.args)>1: reply_text=" ".join(context.args[1:])
    else:
        if len(context.args)<2: await update.effective_message.reply_text("Usage: /shadowreply <trigger> <reply>"); return
        reply_text=" ".join(context.args[1:]); media_type="text"
    uid=update.effective_user.id if update.effective_user else 0
    await db._exec("INSERT OR REPLACE INTO shadow_replies(chat_id,trigger,reply_text,media_type,file_id,created_by) VALUES(?,?,?,?,?,?)",(cid,trigger,reply_text,media_type,file_id,uid))
    await update.effective_message.reply_html(f"👻 Shadow-reply <code>{esc(trigger)}</code> saved — trigger will be deleted and reposted by me.")
    await log_to_support(context,f"ADD SHADOW {trigger}",cid,uid,detail=trigger)

@perm_required("can_change_info")
async def cmd_delshadowreply(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args: await update.effective_message.reply_text("Usage: /delshadowreply <trigger>"); return
    trig=context.args[0].lower(); cnt=await db._exec("DELETE FROM shadow_replies WHERE chat_id=? AND lower(trigger)=?",(cid,trig))
    if cnt: await update.effective_message.reply_html(f"Removed shadow-reply <code>{esc(trig)}</code>")
    else: await update.effective_message.reply_text(f"Not found: {trig}")

@admin_required
async def cmd_shadowreplies(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    rows=await db._exec("SELECT trigger, media_type FROM shadow_replies WHERE chat_id=? ORDER BY trigger",(cid,),fetch="all")
    if not rows: await update.effective_message.reply_text("No shadow-replies. Use /shadowreply <trigger> <reply>"); return
    await update.effective_message.reply_html("👻 <b>Shadow-replies:</b>\n"+"\n".join(f"• <code>{esc(r[0])}</code> ({esc(r[1] or 'text')})" for r in rows))

async def handle_shadow_replies(update,context):
    msg=update.effective_message
    if not msg or update.effective_chat.type=="private": return
    if msg.text and msg.text.startswith("/"): return
    text=(msg.text or msg.caption or "").lower()
    if not text: return
    cid=update.effective_chat.id
    rows=await db._exec("SELECT trigger, reply_text, media_type, file_id FROM shadow_replies WHERE chat_id=?",(cid,),fetch="all")
    for trig, reply_text, mtype, fid in rows or []:
        if trig and trig.lower() in text:
            # delete the trigger FIRST, then republish as bot
            try: await msg.delete()
            except Exception:
                try: await context.bot.delete_message(cid,msg.message_id)
                except Exception: return
            async def _send_shadow(plain=False):
                pm=None if plain else ParseMode.HTML
                if mtype=="photo": await context.bot.send_photo(cid, fid, caption=reply_text or None, parse_mode=pm)
                elif mtype=="video": await context.bot.send_video(cid, fid, caption=reply_text or None, parse_mode=pm)
                elif mtype=="document": await context.bot.send_document(cid, fid, caption=reply_text or None, parse_mode=pm)
                elif mtype=="sticker": await context.bot.send_sticker(cid, fid)
                elif mtype=="animation": await context.bot.send_animation(cid, fid, caption=reply_text or None, parse_mode=pm)
                elif reply_text: await context.bot.send_message(cid, _strip_tags(reply_text) if plain else reply_text, parse_mode=pm)
            try:
                await _send_shadow(False)
            except BadRequest:
                try: await _send_shadow(True)
                except Exception as e: log.debug("shadow reply send err %s",e)
            except Exception as e: log.debug("shadow reply send err %s",e)
            raise ApplicationHandlerStop

# ── Mass mentions (strict batches of 5, 3s interval; admin-only) ──
async def _mention_batches(update,context,users,header):
    if not await is_admin(update,context):
        await update.effective_message.reply_text("🚫 Only admins can use mass mentions."); return
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not users:
        await update.effective_message.reply_text("No active users known yet — users must chat first."); return
    text=" ".join(context.args) if context.args else ""
    sent=0
    for i in range(0,len(users),TAG_BATCH_SIZE):
        batch=users[i:i+TAG_BATCH_SIZE]
        mentions=" ".join(mention_html(u[0] if isinstance(u,tuple) else u, u[2] if isinstance(u,tuple) and len(u)>2 else (u[1] or "user")) for u in batch)
        body=f"{esc(text)}\n{mentions}" if text else mentions
        try:
            await context.bot.send_message(cid,body,parse_mode=ParseMode.HTML)
            sent+=len(batch)
        except Exception as e:
            log.debug("tag batch err %s",e)
        if i+TAG_BATCH_SIZE<len(users):
            await asyncio.sleep(TAG_BATCH_DELAY)
    await update.effective_message.reply_text(f"📣 Pinged {sent} users in {(sent+TAG_BATCH_SIZE-1)//TAG_BATCH_SIZE} batches.")

@perm_required("can_manage_chat")
async def cmd_all(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    users=await db.get_active_users(cid,500)
    await _mention_batches(update,context,users,"📣")

@perm_required("can_manage_chat")
async def cmd_admins(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    try:
        admins=await context.bot.get_chat_administrators(cid)
        users=[(a.user.id,a.user.username,a.user.full_name) for a in admins if not a.user.is_bot]
    except Exception as e:
        await update.effective_message.reply_text(f"Failed: {e}"); return
    await _mention_batches(update,context,users,"👮")

# ── /id ──
async def cmd_id(update,context):
    msg=update.effective_message; chat=update.effective_chat
    lines=[f"💬 Chat ID: <code>{chat.id}</code>" if chat else "Chat ID: ?"]
    if update.effective_user: lines.append(f"👤 Your ID: <code>{update.effective_user.id}</code>")
    if msg and msg.reply_to_message and msg.reply_to_message.from_user:
        lines.append(f"↩️ Replied user ID: <code>{msg.reply_to_message.from_user.id}</code>")
    await msg.reply_html("\n".join(lines))

# ── Wordle (duplicate-letter aware, dictionary-validated) ──
async def cmd_wordle(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    length=5
    if context.args:
        try:
            length=int(context.args[0])
            if length not in (4,5,6): raise ValueError
        except Exception:
            await update.effective_message.reply_text("Usage: /wordle [4|5|6]"); return
    existing=await db.get_game(cid)
    if existing: await update.effective_message.reply_text("📚 A Wordle game is already running. Use /endwordle to stop it."); return
    uid=update.effective_user.id
    word=random.choice(WORD_BANK[length])
    await db.start_game(cid,word,uid)
    max_att=await db.get_max_attempts(cid)
    board=Emojify.stack_emojify(word,[],length,max_att)
    sent=await update.effective_message.reply_html(board)
    try: await db.set_board_msg(cid, sent.message_id)
    except Exception: pass
    await log_to_support(context,f"WORDLE start {length}l",cid,uid)

async def _end_wordle(update,context,announce=True):
    cid=await effective_chat_id(update,context)
    if not cid: return None
    game=await db.get_game(cid)
    if not game:
        if announce: await update.effective_message.reply_text("No active Wordle game.")
        return None
    word,length,starter_id,attempts,guesses_json,board_msg_id=game
    await db.stop_game(cid)
    return word,length,starter_id,attempts

@admin_required
async def cmd_endwordle(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    game=await db.get_game(cid)
    if not game: await update.effective_message.reply_text("No active Wordle game."); return
    word=game[0]
    await db.stop_game(cid)
    await update.effective_message.reply_html(f"🛑 Wordle ended. The word was <b>{esc(word.upper())}</b>")

@admin_required
async def cmd_stopwordle(update,context): await cmd_endwordle(update,context)

async def cmd_attempts(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    if not context.args:
        n=await db.get_max_attempts(cid); await update.effective_message.reply_text(f"🎯 Wordle max attempts: {n} (default 25)"); return
    if not await is_admin(update,context): await update.effective_message.reply_text("🚫 Only admins can change attempts."); return
    try:
        n=int(context.args[0])
        if not (1<=n<=100): raise ValueError
    except Exception:
        await update.effective_message.reply_text("Usage: /attempts <1-100>"); return
    await db.set_max_attempts(cid,n); await update.effective_message.reply_text(f"🎯 Wordle max attempts set to {n}")

async def cmd_top(update,context):
    cid=update.effective_chat.id if update.effective_chat else None
    gtop=await db.top_players(10)
    lines=["🏆 <b>Wordle — Global Top Players</b>"]
    if not gtop: lines.append("No wins recorded yet.")
    for i,(uid,uname,wins) in enumerate(gtop,1):
        medal={1:"🥇",2:"🥈",3:"🥉"}.get(i,f"{i}.")
        lines.append(f"{medal} {esc(uname or str(uid))} — {wins} wins")
    if cid and update.effective_chat.type!="private":
        ltop=await db.get_group_top(cid,10)
        if ltop:
            lines.append("")
            lines.append("🏠 <b>This Group Leaderboard</b>")
            for i,(uid,uname,wins,played) in enumerate(ltop,1):
                medal={1:"🥇",2:"🥈",3:"🥉"}.get(i,f"{i}.")
                lines.append(f"{medal} {esc(uname or str(uid))} — {wins}W/{played}P")
    await update.effective_message.reply_html("\n".join(lines))

async def cmd_mywordle(update,context):
    uid=update.effective_user.id
    stats=await db.get_user_game_stats(uid)
    if not stats: await update.effective_message.reply_text("📚 No Wordle games played yet. Start with /wordle!"); return
    await update.effective_message.reply_html(f"📚 <b>Your Wordle Stats</b>\nPlayer: {esc(stats['username'] or str(uid))}\nWins: {stats['wins']}\nGames played: {stats['played']}")

async def cmd_wordlestats(update,context): await cmd_mywordle(update,context)

async def handle_wordle_guess(update,context):
    msg=update.effective_message
    if not msg or update.effective_chat.type=="private": return
    if not msg.text: return
    text=msg.text.strip().lower()
    if not text.isalpha(): return
    cid=update.effective_chat.id
    game=await db.get_game(cid)
    if not game: return
    word,length,starter_id,attempts,guesses_json,board_msg_id=game
    if len(text)!=length: return
    uid=update.effective_user.id; uname=update.effective_user.username or update.effective_user.full_name
    try: guesses=json.loads(guesses_json or "[]")
    except Exception: guesses=[]
    if any(g.get("word","").lower()==text for g in guesses):
        await msg.reply_html(f"🔁 <code>{esc(text.upper())}</code> was already guessed."); return
    if not is_valid_word(text,length):
        await msg.reply_html(f"❌ <code>{esc(text.upper())}</code> is not in the dictionary.")
        return
    scored=Emojify.score_word(word,text)
    guesses.append({"word":text,"scored":scored,"username":uname})
    await db.set_guesses(cid,json.dumps(guesses))
    await db.bump_attempts(cid)
    attempts=attempts+1
    max_att=await db.get_max_attempts(cid)
    won = (text==word.lower())
    lost = (not won) and (attempts>=max_att)
    board=Emojify.stack_emojify(word,guesses,length,max_att)
    if board_msg_id:
        try: await context.bot.edit_message_text(board,chat_id=cid,message_id=board_msg_id,parse_mode=ParseMode.HTML)
        except Exception:
            try: await msg.reply_html(board)
            except Exception: pass
    else:
        try: await msg.reply_html(board)
        except Exception: pass
    if won or lost:
        await db.stop_game(cid)
        try:
            await db.record_game(cid,uid,uname,word,length,won,attempts)
        except Exception as e: log.debug("record_game fail %s",e)
        if won:
            await msg.reply_html(f"🎉 {mention_html(uid,update.effective_user.full_name)} solved <b>{esc(word.upper())}</b> in {attempts}/{max_att} attempts! +1 win")
        else:
            await msg.reply_html(f"💀 Out of attempts! The word was <b>{esc(word.upper())}</b>. Better luck next time.")
        await log_to_support(context,f"WORDLE {'WIN' if won else 'LOSS'} {word} by {uid}",cid,uid)

# ── Group Arena (chatfight) — message activity ranking ──
ARENA_PERIODS={"today":"📅 Today","week":"🗓️ This Week","month":"📆 This Month","all":"🏆 Overall"}
def _arena_keyboard(active):
    order=["today","week","month","all"]
    btns=[InlineKeyboardButton(("✅ " if p==active else "")+ARENA_PERIODS[p], callback_data=f"arena_{p}") for p in order]
    return InlineKeyboardMarkup([btns[:2], btns[2:]])
async def _arena_text(cid, title, period):
    rows=await db.get_arena_top_period(cid, period, 15)
    lines=[f"🏟️ <b>Group Arena — {esc(title or str(cid))}</b>", f"<i>Most active chatters — {ARENA_PERIODS[period]}:</i>"]
    if not rows:
        lines.append("No messages in this period yet — start chatting!")
    for i,(uid,uname,fname,msg_count) in enumerate(rows,1):
        medal={1:"🥇",2:"🥈",3:"🥉"}.get(i,f"{i}.")
        lines.append(f"{medal} {esc(fname or uname or str(uid))} — {msg_count} msgs")
    return "\n".join(lines)

async def cmd_arena(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    txt=await _arena_text(cid, update.effective_chat.title if update.effective_chat else None, "today")
    await update.effective_message.reply_html(txt, reply_markup=_arena_keyboard("today"))

async def cb_arena(update,context):
    q=update.callback_query
    if not q or not q.data or not q.data.startswith("arena_"): return
    period=q.data.replace("arena_","",1)
    if period not in ARENA_PERIODS:
        try: await q.answer()
        except Exception: pass
        return
    chat=update.effective_chat
    if not chat:
        try: await q.answer()
        except Exception: pass
        return
    txt=await _arena_text(chat.id, chat.title, period)
    try: await q.answer()
    except Exception: pass
    try: await q.edit_message_text(txt, parse_mode=ParseMode.HTML, reply_markup=_arena_keyboard(period))
    except Exception: pass

async def cmd_myarena(update,context):
    cid=await effective_chat_id(update,context)
    if not cid: return
    uid=update.effective_user.id
    n=await db.get_user_arena(cid,uid)
    await update.effective_message.reply_html(f"🏟️ You have <b>{n}</b> messages in this group's Arena.")

# ── Connections (multi-group private control) ──
@admin_required
async def cmd_connect(update,context):
    chat=update.effective_chat
    uid=update.effective_user.id
    if chat.type=="private":
        if not context.args:
            conns=await db.get_connections(uid)
            if not conns: await update.effective_message.reply_text("No connections. Use /connect <chat_id> for a group where you're admin, or send /connect in the group."); return
            await update.effective_message.reply_html("🔌 <b>Your connections:</b>\n"+"\n".join(f"• <code>{c}</code> — {esc(t or '')}" for c,t in conns)); return
        val=context.args[0]
        if not val.lstrip("-").isdigit(): await update.effective_message.reply_text("Usage: /connect <chat_id>"); return
        gid=int(val)
        try:
            m=await context.bot.get_chat_member(gid,uid)
            if m.status not in (ChatMemberStatus.ADMINISTRATOR,ChatMemberStatus.OWNER): await update.effective_message.reply_text("🚫 You must be admin of that group."); return
            ch=await context.bot.get_chat(gid)
            await db.set_connection(uid,gid,ch.title or str(gid))
            await db.set_config(f"active_conn_{uid}",str(gid))
            await update.effective_message.reply_html(f"✅ Connected to <code>{gid}</code> — {esc(ch.title or '')}")
        except Exception as e: await update.effective_message.reply_text(f"Failed: {e}")
        return
    # in group
    if chat.type=="group" or chat.type=="supergroup":
        try:
            m=await context.bot.get_chat_member(chat.id,uid)
            if m.status not in (ChatMemberStatus.ADMINISTRATOR,ChatMemberStatus.OWNER): await update.effective_message.reply_text("🚫 Only admins can connect."); return
            await db.set_connection(uid,chat.id,chat.title or str(chat.id))
            await db.set_config(f"active_conn_{uid}",str(chat.id))
            await update.effective_message.reply_text("✅ Connected — manage this group from private with /connect.")
        except Exception as e: await update.effective_message.reply_text(f"Failed: {e}")

@admin_required
async def cmd_disconnect(update,context):
    chat=update.effective_chat; uid=update.effective_user.id
    if chat.type=="private":
        if context.args and context.args[0].lower()=="all":
            await db.remove_all_connections(uid); await db.set_config(f"active_conn_{uid}",""); await update.effective_message.reply_text("🔌 All connections removed."); return
        if context.args and context.args[0].lstrip("-").isdigit():
            target=int(context.args[0]); await db.remove_connection(uid,target); await update.effective_message.reply_html(f"🔌 Disconnected <code>{target}</code>"); return
        active=await db.get_config(f"active_conn_{uid}")
        if active and active.lstrip("-").isdigit():
            await db.remove_connection(uid,int(active)); await db.set_config(f"active_conn_{uid}",""); await update.effective_message.reply_html(f"🔌 Disconnected <code>{active}</code>"); return
        await update.effective_message.reply_text("Usage: /disconnect <chat_id|all>"); return
    await db.remove_connection(uid,chat.id)
    active=await db.get_config(f"active_conn_{uid}")
    if active and active.lstrip("-").isdigit() and int(active)==chat.id: await db.set_config(f"active_conn_{uid}","")
    await update.effective_message.reply_text("🔌 Disconnected this group.")

@admin_required
async def cmd_connections(update,context):
    uid=update.effective_user.id
    conns=await db.get_connections(uid)
    if not conns: await update.effective_message.reply_text("No connections yet."); return
    active=await db.get_config(f"active_conn_{uid}")
    lines=["🔌 <b>Your connections</b> (active marked ✅):"]
    for c,t in conns:
        mark="✅" if active and active.lstrip("-").isdigit() and int(active)==c else "▫️"
        lines.append(f"{mark} <code>{c}</code> — {esc(t or '')}")
    await update.effective_message.reply_html("\n".join(lines))

# ── Export / Import (group config as JSON) ──
async def cmd_export(update,context):
    if not await is_group_owner(update,context):
        await update.effective_message.reply_text("🔒 Only Group Owner or Bot Owner can export."); return
    cid=await effective_chat_id(update,context)
    if not cid: return
    try:
        s=await db.get_settings(cid)
        wtext,gtext,won,gon,wmtype,wfid,gmtype,gfid=await db.get_greetings(cid)
        locks=await db.list_locks(cid)
        notes=await db.list_notes(cid)
        notes_d={n:await db.get_note(cid,n) for n in notes}
        filters=await db.list_filters(cid)
        filters_d={f:(await db._exec("SELECT reply_text, media_type, file_id FROM filters WHERE chat_id=? AND lower(trigger)=?",(cid,f.lower()),fetch="one")) for f in filters}
        payload={
            "meta":{"bot":"Miss Sona","version":"6.0","chat_id":cid,"exported":datetime.datetime.now().isoformat()},
            "settings":{k:(bool(v) if isinstance(v,int) and k not in ("flood_limit","game_max_attempts","anonadmin") else v) for k,v in s.items()},
            "greetings":{"welcome_text":wtext,"goodbye_text":gtext,"welcome_on":bool(won),"goodbye_on":bool(gon)},
            "locks":locks,
            "rules":await db.get_rules(cid),
            "privaterules":await db.get_privaterules(cid),
            "notes":notes_d,
            "filters":{k:(list(v) if v else None) for k,v in filters_d.items()},
            "blocklist":await db.list_blocklist(cid),
            "allowlist":await db.list_allow(cid),
            "warns":dict(zip(["limit","mode"],await db.get_warns_settings(cid))),
        }
        raw=json.dumps(payload,indent=2,ensure_ascii=False)
        doc=io.BytesIO(raw.encode("utf-8"))
        doc.name=f"miss_sona_export_{cid}.json"
        await update.effective_message.reply_document(document=doc,filename=f"miss_sona_export_{cid}.json",caption=f"📤 Miss Sona export for <code>{cid}</code> — keep it safe, restore with /import as reply.",parse_mode=ParseMode.HTML)
        await log_to_support(context,f"EXPORT {cid}",cid,update.effective_user.id)
    except Exception as e:
        log.exception("export fail"); await update.effective_message.reply_text(f"Export failed: {e}")

@perm_required("can_change_info")
async def cmd_import(update,context):
    if not await is_group_owner(update,context):
        await update.effective_message.reply_text("🔒 Only Group Owner or Bot Owner can import."); return
    cid=await effective_chat_id(update,context)
    if not cid: return
    rep=update.effective_message.reply_to_message
    if not rep or not rep.document:
        await update.effective_message.reply_text("Reply to a Miss Sona JSON export with /import"); return
    if rep.document.file_size and rep.document.file_size>2*1024*1024:
        await update.effective_message.reply_text("File too large (max 2 MB)."); return
    try:
        f=await context.bot.get_file(rep.document.file_id)
        bio=io.BytesIO(); await f.download_to_memory(bio)
        payload=json.loads(bio.getvalue().decode("utf-8"))
        if not isinstance(payload,dict) or "settings" not in payload:
            await update.effective_message.reply_text("Invalid export file."); return
        # settings
        for k,v in (payload.get("settings") or {}).items():
            if k in DEFAULT_SETTINGS:
                try: await db.set_setting(cid,k,int(v) if isinstance(v,int) else v)
                except Exception: pass
        # greetings
        gr=payload.get("greetings") or {}
        if gr.get("welcome_text"): await db.set_welcome(cid,gr["welcome_text"],None,None)
        if gr.get("goodbye_text"): await db.set_goodbye(cid,gr["goodbye_text"])
        await db.set_setting(cid,"welcome_on",1 if gr.get("welcome_on",True) else 0)
        await db.set_setting(cid,"goodbye_on",1 if gr.get("goodbye_on",False) else 0)
        # locks (replace)
        await db._exec("DELETE FROM locks WHERE chat_id=?",(cid,))
        for l in payload.get("locks") or []:
            await db.set_lock(cid,str(l),True)
        # rules
        if payload.get("rules"): await db.set_rules(cid,payload["rules"])
        if isinstance(payload.get("privaterules"),bool): await db.set_privaterules(cid,payload["privaterules"])
        # notes
        for n,c in (payload.get("notes") or {}).items():
            await db.set_note(cid,n,c or "",update.effective_user.id)
        # filters
        for f_trig, val in (payload.get("filters") or {}).items():
            if val: await db.set_filter(cid,f_trig,val[0] or "",val[1],val[2])
        # blocklist / allowlist (replace)
        await db._exec("DELETE FROM blocklists WHERE chat_id=?",(cid,))
        for w in payload.get("blocklist") or []: await db.add_blocklist(cid,str(w))
        await db._exec("DELETE FROM allowlist WHERE chat_id=?",(cid,))
        for w in payload.get("allowlist") or []: await db.add_allow(cid,str(w))
        # warns
        wr=payload.get("warns") or {}
        if str(wr.get("limit","")).isdigit(): await db.set_warn_limit(cid,int(wr["limit"]))
        if wr.get("mode"): await db.set_warn_mode(cid,str(wr["mode"]))
        await update.effective_message.reply_text("✅ Import complete — settings, greetings, locks, rules, notes, filters, lists restored.")
        await log_to_support(context,f"IMPORT {cid}",cid,update.effective_user.id)
    except json.JSONDecodeError:
        await update.effective_message.reply_text("Invalid JSON file.")
    except Exception as e:
        log.exception("import fail"); await update.effective_message.reply_text(f"Import failed: {e}")

# ── /start & /help ──
START_TEXT="👋 <b>Hey friends! This is Miss Sona</b> — an all-in-one Telegram protection and group management bot, including TOS AI.\n\nBuilt with ❤️ by <b>The Secret Squad</b>"
def _start_keyboard():
    return InlineKeyboardMarkup([[InlineKeyboardButton("📖 Help", callback_data="start_help")]])
HELP_TEXT="""📖 <b>Miss Sona — All Commands</b>

🛡️ <b>Moderation</b>
/ban /tban /sban /dban — ban (temp/silent/delete-msg) · /unban
/mute /tmute /smute /dmute — mute · /unmute · /kick
/promote /demote · /adminlist · /admincache · /anonadmin on|off · /id

⚠️ <b>Warnings</b>
/warn · /warns · /rmwarn · /resetwarn · /resetallwarns
/warnings · /warnlimit · /warnmode

✅ <b>Trust &amp; Approval</b>
/approve /unapprove · /trust /untrust

🌐 <b>Banned Words &amp; Federation</b>
/addbword /rmbword /listbwords
/fban /unfban /listfbans

📜 <b>Rules &amp; Notes</b>
/rules /setrules /privaterules /resetrules
/setnote /getnote (#name also works) /delnote

🔒 <b>Locks &amp; Security</b>
/locks · /lock /unlock /locktypes · /lockwarns
/allowlist /rmallowlist /rmallowlistall · /whitelist
/blocklist /rmblocklist
/setflood /setfloodmode · /tos on|off
/cleanwelcome /cleanservice

🎛️ <b>Filters &amp; Shadow Replies</b>
/filter /filters /stop /stopall
/shadowreply /delshadowreply /shadowreplies

👋 <b>Greetings</b>
/setwelcome /resetwelcome /welcome on|off
/setgoodbye /resetgoodbye /goodbye on|off

🎮 <b>Games &amp; Arena</b>
/wordle [4|5|6] · /endwordle · /attempts
/top · /mywordle
/arena (📅 Today · buttons: This Week / This Month / Overall) · /myarena

📣 <b>Mass Mentions</b>
/all · /admins

🔌 <b>Connections &amp; Settings</b>
/connect /disconnect /connections
/disable /enable · /export /import

📊 <b>Support &amp; Logs</b>
/support /setlog · /logs · /banlogs · /menu"""

async def cmd_start(update,context):
    await update.effective_message.reply_html(START_TEXT, reply_markup=_start_keyboard())

async def cmd_help(update,context):
    await update.effective_message.reply_html(HELP_TEXT, reply_markup=_start_keyboard())

async def cb_start_help(update,context):
    q=update.callback_query
    if not q or not q.data: return
    try: await q.answer()
    except Exception: pass
    if q.data=="start_help":
        try: await q.edit_message_text(HELP_TEXT, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅ Back", callback_data="start_back")]]))
        except Exception:
            try: await q.message.reply_html(HELP_TEXT)
            except Exception: pass
    elif q.data=="start_back":
        try: await q.edit_message_text(START_TEXT, parse_mode=ParseMode.HTML, reply_markup=_start_keyboard())
        except Exception: pass

# ── Inline menus ──
async def cmd_menu(update,context):
    kb=[
        [InlineKeyboardButton("🎮 Games",callback_data="menu_games"),InlineKeyboardButton("🛡️ Moderation",callback_data="menu_mod")],
        [InlineKeyboardButton("🔒 Locks & TOS AI",callback_data="menu_locks"),InlineKeyboardButton("👋 Greetings",callback_data="menu_greet")],
        [InlineKeyboardButton("📄 Full /help",callback_data="menu_help"),InlineKeyboardButton("✖ Close",callback_data="menu_close")],
    ]
    await update.effective_message.reply_html("🎛 <b>Miss Sona — Quick Menu</b>",reply_markup=InlineKeyboardMarkup(kb))

async def cb_menu(update,context):
    q=update.callback_query
    if not q or not q.data: return
    await q.answer()
    data=q.data
    if data=="menu_close":
        try: await q.message.delete()
        except Exception: pass
        return
    if data=="menu_back":
        kb=[
            [InlineKeyboardButton("🎮 Games",callback_data="menu_games"),InlineKeyboardButton("🛡️ Moderation",callback_data="menu_mod")],
            [InlineKeyboardButton("🔒 Locks & TOS AI",callback_data="menu_locks"),InlineKeyboardButton("👋 Greetings",callback_data="menu_greet")],
            [InlineKeyboardButton("📄 Full /help",callback_data="menu_help"),InlineKeyboardButton("✖ Close",callback_data="menu_close")],
        ]
        try: await q.edit_message_text("🎛 <b>Miss Sona — Quick Menu</b>",parse_mode=ParseMode.HTML,reply_markup=InlineKeyboardMarkup(kb))
        except Exception: pass
        return
    if data=="menu_games":
        txt="🎮 <b>Games</b>\n/wordle [4|5|6] — start Wordle (validated dictionary)\n/wordle 5 — 5-letter game\nSend words as guesses · /attempts to view/set max attempts\n/top — global + group leaderboard · /mywordle — your stats\n/arena — Group Arena (most active chatters) · /myarena — your count"
    elif data=="menu_mod":
        txt="🛡️ <b>Moderation</b>\n/ban /tban /sban /dban /unban · /mute /smute /tmute /dmute /unmute · /kick\n/warn /rmwarn /resetwarn /resetallwarns · /warnlimit /warnmode /warnings\n/promote /demote /approve /unapprove /trust /untrust\n/antiflood via /setflood /setfloodmode · /lockwarns · OCR + TOS-AI auto-purge"
    elif data=="menu_locks":
        txt="🔒 <b>Locks & TOS AI</b>\n/locks — panel · /lock <type> /unlock <type>\n/locktypes — full list · /allowlist /rmallowlist · /blocklist /rmblocklist\n/tos on|off — TOS-AI shield (open-source AI + keyword filter)\n/setflood /setfloodmode — flood control"
    elif data=="menu_greet":
        txt="👋 <b>Greetings</b>\n/setwelcome <text> — or reply to media\n/resetwelcome · /welcome on|off · /cleanwelcome on|off\n/setgoodbye <text> · /resetgoodbye · /goodbye on|off · /cleanservice on|off\nButtons: welcome supports media captions."
    elif data=="menu_help":
        txt="📄 Use /help for the full list, or the PDF manual for offline reference."
    else:
        txt="Unknown menu."
    try: await q.edit_message_text(txt,parse_mode=ParseMode.HTML,reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅ Back",callback_data="menu_back")]]))
    except Exception:
        try: await q.message.reply_html(txt)
        except Exception: pass

# ── cmd_fban usage note for help: applied federation-wide at enforcement points ──

# ── Handler groups ──
G_UNVERIFIED=-3; G_TOS=-2; G_ACTIVITY=-1; G_CMD=0; G_SEC=1; G_SHADOW=2; G_FILTER=3; G_NOTES=4; G_WORDLE=5

async def error_handler(update,context):
    err=context.error
    try:
        if isinstance(err, Forbidden):
            log.warning("Forbidden (bot lacks rights?): %s", err)
        elif isinstance(err, BadRequest):
            log.warning("Bad request: %s", err)
        else:
            log.error("Handler error: %s", err, exc_info=err)
    except Exception as e:
        log.error("error_handler failed: %s", e)

async def post_init(app):
    await db.init()
    log.info("%s started — support: %s", BRAND_NAME, SUPPORT_LINK)

async def post_shutdown(app):
    log.info("%s v6.0 shutting down — bye!", BRAND_NAME)

def build_app():
    if BOT_TOKEN=="PUT_YOUR_TOKEN_HERE" or not BOT_TOKEN:
        log.critical("BOT_TOKEN not set — export BOT_TOKEN=<your token> (and OWNER_ID=<your user id>)")
        sys.exit(1)
    app=(Application.builder().token(BOT_TOKEN).post_init(post_init).post_shutdown(post_shutdown).build())
    def add_cmd(names, func):
        if isinstance(names,str): names=[names]
        app.add_handler(CommandHandler(names, disable_guard(func)), group=G_CMD)
    # CAPTCHA gate runs before everything else — unverified members' messages are hidden
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, handle_unverified), group=G_UNVERIFIED)
    # TOS-AI shield runs BEFORE everything else
    app.add_handler(MessageHandler((filters.TEXT|filters.CAPTION)&~filters.COMMAND, handle_tos_violation), group=G_TOS)
    # Activity tracking + service cleanup
    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, greet_new_members), group=G_ACTIVITY)
    app.add_handler(MessageHandler(filters.StatusUpdate.LEFT_CHAT_MEMBER, greet_left_members), group=G_ACTIVITY)
    app.add_handler(MessageHandler(filters.ALL, track_activity), group=G_ACTIVITY)
    # callbacks
    app.add_handler(CallbackQueryHandler(cb_captcha, pattern=r"^captcha_\d+$"), group=G_CMD)
    app.add_handler(CallbackQueryHandler(cb_toggle_locks, pattern=r"^(toggle_|close_locks)"), group=G_CMD)
    app.add_handler(CallbackQueryHandler(cb_menu, pattern=r"^menu_"), group=G_CMD)
    app.add_handler(CallbackQueryHandler(cb_arena, pattern=r"^arena_(today|week|month|all)$"), group=G_CMD)
    app.add_handler(CallbackQueryHandler(cb_start_help, pattern=r"^start_(help|back)$"), group=G_CMD)
    # ── commands ──
    add_cmd(["start"], cmd_start)
    add_cmd(["help"], cmd_help)
    add_cmd(["menu"], cmd_menu)
    # moderation
    add_cmd(["ban","sban","dban","tban"], cmd_ban)
    add_cmd(["unban"], cmd_unban)
    add_cmd(["mute","smute","tmute","dmute"], cmd_mute)
    add_cmd(["unmute"], cmd_unmute)
    add_cmd(["kick"], cmd_kick)
    add_cmd(["warn"], cmd_warn)
    add_cmd(["warns"], cmd_warns)
    add_cmd(["rmwarn"], cmd_rmwarn)
    add_cmd(["resetwarn"], cmd_resetwarn)
    add_cmd(["resetallwarns"], cmd_resetallwarns)
    add_cmd(["warnings"], cmd_warnings)
    add_cmd(["warnmode"], cmd_warnmode)
    add_cmd(["warnlimit"], cmd_warnlimit)
    add_cmd(["adminlist"], cmd_adminlist)
    add_cmd(["admincache"], cmd_admincache)
    add_cmd(["anonadmin"], cmd_anonadmin)
    add_cmd(["promote"], cmd_promote)
    add_cmd(["demote"], cmd_demote)
    add_cmd(["approve"], cmd_approve)
    add_cmd(["unapprove"], cmd_unapprove)
    # rules & notes
    add_cmd(["rules"], cmd_rules)
    add_cmd(["setrules"], cmd_setrules)
    add_cmd(["privaterules"], cmd_privaterules)
    add_cmd(["resetrules"], cmd_resetrules)
    add_cmd(["setnote"], cmd_setnote)
    add_cmd(["getnote","note","notes"], cmd_getnote)
    add_cmd(["delnote"], cmd_delnote)
    # trust
    add_cmd(["trust"], cmd_trust)
    add_cmd(["untrust"], cmd_untrust)
    # vault (banned words)
    add_cmd(["addbword","addbanword"], cmd_addbanword)
    add_cmd(["rmbword","rmbanword"], cmd_rmbanword)
    add_cmd(["listbwords","listbanwords"], cmd_listbanwords)
    # federation bans
    add_cmd(["fban"], cmd_fban)
    add_cmd(["unfban"], cmd_unfban)
    add_cmd(["listfbans"], cmd_listfbans)
    # locks & lists
    add_cmd(["lock"], cmd_lock)
    add_cmd(["unlock"], cmd_unlock)
    add_cmd(["locks"], cmd_locks_panel)
    add_cmd(["locktypes"], cmd_locktypes)
    add_cmd(["lockwarns"], cmd_lockwarns)
    add_cmd(["allowlist"], cmd_allowlist)
    add_cmd(["rmallowlist"], cmd_rmallowlist)
    add_cmd(["rmallowlistall"], cmd_rmallowlistall)
    add_cmd(["whitelist"], cmd_whitelist)
    add_cmd(["blocklist"], cmd_blocklist)
    add_cmd(["rmblocklist"], cmd_rmblocklist)
    add_cmd(["setflood"], cmd_setflood)
    add_cmd(["setfloodmode"], cmd_setfloodmode)
    add_cmd(["tos","tosprotection"], cmd_tosprotection)
    add_cmd(["cleanwelcome"], cmd_cleanwelcome)
    add_cmd(["cleanservice"], cmd_cleanservice)
    # support & logs
    add_cmd(["support"], cmd_support)
    add_cmd(["setlog"], cmd_setlog)
    add_cmd(["logs","modlogs","modlog"], cmd_modlogs)
    add_cmd(["banlogs"], cmd_banlogs)
    # filters
    add_cmd(["filter","addfilter"], cmd_addfilter)
    add_cmd(["filters","filterlist"], cmd_filters_list)
    add_cmd(["stop","stopfilter"], cmd_stopfilter)
    add_cmd(["stopall"], cmd_stopall)
    # shadow replies
    add_cmd(["shadowreply"], cmd_shadowreply)
    add_cmd(["delshadowreply","rmshadow"], cmd_delshadowreply)
    add_cmd(["shadowreplies"], cmd_shadowreplies)
    # mass mentions (admin-only)
    add_cmd(["all"], cmd_all)
    add_cmd(["admins"], cmd_admins)
    # games
    add_cmd(["wordle"], cmd_wordle)
    add_cmd(["endwordle","stopwordle"], cmd_endwordle)
    add_cmd(["attempts","setattempts"], cmd_attempts)
    add_cmd(["top","leaderboard"], cmd_top)
    add_cmd(["mywordle","wordlestats"], cmd_mywordle)
    add_cmd(["arena","chatfight"], cmd_arena)
    add_cmd(["myarena","mychatfight"], cmd_myarena)
    # connections
    add_cmd(["connect"], cmd_connect)
    add_cmd(["disconnect"], cmd_disconnect)
    add_cmd(["connections"], cmd_connections)
    # disable / enable
    add_cmd(["disable"], cmd_disable)
    add_cmd(["enable"], cmd_enable)
    # export / import
    add_cmd(["export"], cmd_export)
    add_cmd(["import"], cmd_import)
    # greetings
    add_cmd(["setwelcome"], cmd_setwelcome)
    add_cmd(["resetwelcome"], cmd_resetwelcome)
    add_cmd(["setgoodbye"], cmd_setgoodbye)
    add_cmd(["resetgoodbye"], cmd_resetgoodbye)
    add_cmd(["welcome"], cmd_welcome)
    add_cmd(["goodbye"], cmd_goodbye)
    # misc
    add_cmd(["id"], cmd_id)
    # text handlers by group
    app.add_handler(MessageHandler(filters.TEXT&~filters.COMMAND, handle_security), group=G_SEC)
    app.add_handler(MessageHandler(filters.PHOTO|filters.Document.ALL|filters.VIDEO|filters.ANIMATION|filters.Sticker.ALL|filters.VIDEO_NOTE|filters.AUDIO|filters.VOICE, handle_photo), group=G_SEC)
    app.add_handler(MessageHandler((filters.TEXT|filters.CAPTION)&~filters.COMMAND, handle_shadow_replies), group=G_SHADOW)
    app.add_handler(MessageHandler((filters.TEXT|filters.CAPTION)&~filters.COMMAND, handle_filters), group=G_FILTER)
    app.add_handler(MessageHandler(filters.TEXT&~filters.COMMAND, hashtag_note_handler), group=G_NOTES)
    app.add_handler(MessageHandler(filters.TEXT&~filters.COMMAND, handle_wordle_guess), group=G_WORDLE)
    app.add_error_handler(error_handler)
    return app

def main():
    app=build_app()
    log.info("Starting polling…")
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True)

if __name__=="__main__":
    main()
