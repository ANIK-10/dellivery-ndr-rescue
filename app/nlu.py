"""Understanding layer for English, Hindi, Hinglish and Tamil (plus romanised Tamil).

Deterministic on purpose: it is free, instant, testable, and it means a customer's address never has to leave
our servers. The LLM (llm.py) is only asked about messages this layer cannot place.
"""
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

SLOTS = ("morning", "afternoon", "evening")
# Clock times of each slot, IST: morning 9 am to 12 pm, afternoon 12 to 4 pm, evening 4 to 8 pm.
SLOT_HOURS = {"morning": (9, 12), "afternoon": (12, 16), "evening": (16, 20)}
OPEN_HOUR, CLOSE_HOUR = 9, 20
MAX_AHEAD = 3
# Last IST hour at which a same-day slot can still be offered.
SLOT_CUTOFF = {"morning": 11, "afternoon": 15, "evening": 19}

_DIGITS = str.maketrans("०१२३४५६७८९௦௧௨௩௪௫௬௭௮௯", "01234567890123456789")


def norm(text: str) -> str:
    """Fold the many ways the same Indic word is typed (nukta, chandrabindu, joiners) and all digits to ASCII."""
    t = unicodedata.normalize("NFC", text).translate(_DIGITS)
    t = t.replace("\u093c", "").replace("\u0901", "\u0902").replace("\u200c", "").replace("\u200d", "")
    t = t.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"').replace("।", ". ")
    return re.sub(r"[ \t]+", " ", t).strip()


def rx(latin: str = "", hi: str = "", ta: str = "") -> re.Pattern:
    """One pattern over three scripts. Python's \\b does not understand Indic vowel signs, so each script gets its
    own boundary. Tamil only gets a left boundary because it glues case endings on to the word."""
    parts = []
    if latin:
        parts.append(rf"(?<![a-z0-9_])(?:{latin})(?![a-z0-9_])")
    if hi:
        parts.append(rf"(?<![\u0900-\u097f])(?:{norm(hi)})(?![\u0900-\u097f])")
    if ta:
        parts.append(rf"(?<![\u0b80-\u0bff])(?:{norm(ta)})")
    return re.compile("|".join(parts), re.I)


# ---------------------------------------------------------------- language
_EN = rx(r"the|is|it|i|my|you|your|please|yes|want|deliver|tomorrow|today|come|send|what|why|when|who|where|how|not|don't|dont|this|that|was|will|"
         r"can|correct|wrong|order|ordered|address|and|for|me|of|day|after|again|are|have|need|never|give|cancel|morning|afternoon|evening")
_HING = rx(r"haa+n?|han|hai|hain|nahi+n?|nai|kal|parso+n?|parsu|bhej|bhejo|bhejna|karo|kar|kya|mujhe|mera|meri|mere|ghar|aap|tum|main|mein|mai|ko|ka|ki|ke|"
           r"tha|thi|chahiye|chaiye|subah|shaam|sham|dopa?ha?r|theek|thik|sahi|galat|bhai|bhaiya|wapas|vapas|abhi|baad|lo|lunga|lungi|aaj|aa|aao|jao|jana|raha|"
           r"rahi|kaun|kab|kahan|kyun|kyu|kitna|kitne|paisa|paise|pata|pehle|phir|toh|liya|kiya|karna|karta|karti|dena|dedo|band|mat|paas|hoga|hu|hoon|hun|"
           r"accha|acha|ek|bol|bolo|batao|bekaar|bekar|pagal|raat|itwar|ravivar|somvar|somwar|shukravar|shanivar|mangalwar|budhwar|guruwar|matlab|sab|kuch|koi|yeh|woh|sakta|sakte|sakti")
_TANG = rx(r"vendam|venam|venum|vendum|naalai|nalai|naalaikku?|nalaiku|naalaiku|naalaiki|kaalai|kaalaila|madhiyam|mathiyam|maalai|malaiyil|saayangalam|sayangalam|innaiku|innaikku|"
           r"illa|illai|aama|aamaa|aamam|seri|anuppunga|anupunga|vaanga|vaang?a|pannala|pannunga|panunga|panna|enna|yaaru|yaar|ungal|enaku|enakku|kudunga|mudiyuma|mudiyathu|sollunga|nalanaiku|naalanaiku|pin ?code-?u")


def detect_language(text: str) -> str | None:
    t = norm(text)
    if re.search(r"[\u0b80-\u0bff]", t):
        return "ta"
    if re.search(r"[\u0900-\u097f]", t):
        return "hi"
    ta, hing, en = (len(p.findall(t)) for p in (_TANG, _HING, _EN))
    if ta and ta >= hing:
        return "ta"
    if hing and hing * 2 >= en:
        return "hinglish"
    words = re.findall(r"[a-z']+", t.lower())
    return "en" if en and len(words) >= 2 else None


# ---------------------------------------------------------------- intents
_STOP_WORD = re.compile(r"^\W*(?:(?:please|pls|plz|kindly|ok|just)\s+)?(?:stop|unsubscribe|opt[ -]?out|stop ?all|स्टाप|स्टॉप|ஸ்டாப்)"
                        r"(?:[\s,.!]+(?:it|now|please|pls|plz|stop|this|karo|kar ?do|kijiye|करो|कीजिए|பண்ணுங்க|you|idiots?|bhai|sir))*\W*$", re.I)
_STOP_MSG = rx(
    r"(?:stop|quit|cease)\s+(?:\w+\s+){0,2}(?:messag\w*|msgs?|texts?|texting|sms|whats ?app\w*|contact\w*|sending)|"
    r"(?:don't|dont|do not|never)\s+(?:ever\s+)?(?:message|msg|text|contact|whats ?app|sms)\s+(?:me|us|this)|unsubscribe|opt(?:ed)?[ -]?(?:me )?out|"
    r"stop\s+bhejna\s+band\s+karo|(?:messages?|msgs?|sms|whats ?app)\s+(?:\w+\s+){0,2}(?:band|bandh)\s+(?:kar\w*|kijiye)|"
    r"(?:messages?|msgs?|sms|whats ?app)\s+(?:\w+\s+)?(?:mat|na)\s+(?:bhej\w*|kar\w*)|(?:mat|na)\s+(?:bhej\w*|karo)\s+(?:messages?|msgs?|sms)|"
    r"(?:bhejna|messaging)\s+(?:band|bandh|stop)\s+kar\w*|(?:remove|delete|take) (?:me|my (?:number|contact|name))(?: (?:off|from|out))?|messages? (?:anuppa|pannaa?) ?(?:vendam|venam|dheenga|theenga)",
    r"(?:मैसेज|मेसेज|संदेश|मेसेज़|मैसेज़)\s+(?:\S+\s+){0,2}(?:बंद|मत|न)\s*(?:कर\S*|भेज\S*)?|(?:मैसेज|मेसेज|संदेश)\s+भेजना\s+बंद\s+\S+|भेजना\s+बंद\s+\S+|स्टॉप\s+\S+",
    r"(?:மெசேஜ்|செய்தி|மேசேஜ்)\S*\s+(?:\S+\s+)?(?:அனுப்பாதீர்கள்|அனுப்பாதீங்க|அனுப்ப வேண்டாம்|நிறுத்து\S*|வேண்டாம்)|அனுப்புவதை நிறுத்து\S*")
_STOP_BARE = re.compile(r"^\W*(?:(?:please|pls|plz|ab|bas|sab)\s+)?(?:band|bandh|बंद)\s+(?:karo|kar ?do|kijiye|kariye|karein|करो|कर दो|कीजिए|करें)"
                        r"(?:\s+(?:ye|yeh|these|this|sab|सब|ये|यह|plz|please|bhai))*(?:\s+(?:messages?|msgs?|sms|whats ?app|मैसेज|संदेश))?\W*$", re.I)
_PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?|0)?[6-9](?:[\s-]?\d){9}(?!\d)")
_NUMBER_WORDS = re.compile(r"\b(?:(?:my|mera|meri|mere|alternate|alternative|alt|other|another|new|second|dusra|doosra|naya)\s+)*"
                           r"(?:(?:mobile|phone|contact|whatsapp|cell)\s+)?(?:no|num|number|nmbr|nbr|नंबर|நம்பர்)\.?(?:\s*(?:is|hai|:|-|=))?", re.I)
# Frustration that is not abuse: the agent says sorry once, then helps. Abuse keeps its own polite close.
_UPSET = rx(
    r"(?:\d+|two|three|four|many|several|so many|do|teen|char|chaar|kai|kitni|kitne)\s+(?:baar|bar|times|din|days)|again and again|baa?r[ -]baa?r|"
    r"never (?:came|come|showed|turned)|(?:didn't|didnt|did not|doesn't|never) (?:come|show up|turn up|deliver|call|pick)|no ?one (?:came|called)|nobody (?:came|called)|"
    r"(?:aaya|aya|aaye|aye|aayi|ayi)\s+(?:hi\s+)?(?:nahi+n?|nai|nhi)|(?:nahi+n?|nai|nhi)\s+(?:aaya|aya|aaye|aye|aayi|ayi)|koi (?:nahi+n?|nai|nhi) aaya|"
    r"fake|jhoo?th\w*|jhu?th\w*|lying|liars?|you lie|worst|pathetic|useless|horrible|terrible|disgusting|ridiculous|nonsense|unacceptable|"
    r"fed up|frustrat\w*|angry|annoy\w*|irritat\w*|disappoint\w*|upset|sick of|tired of|(?:kya|kaisa) mazaa?k|hadd? (?:hai|ho gayi)|kab tak|"
    r"still waiting|waiting (?:since|for \d+)|wasted? (?:my|of)|waste of time|tang aa gay\w*|pareshan (?:ho gay|hu|hoon|kar diya)\w*",
    r"कोई नहीं आया|नहीं आया|नहीं आए|झूठ|फर्जी|परेशान हो|तंग आ|कितनी बार|बार बार|हद है|हद हो|कब तक|नाराज़|नाराज|गुस्सा",
    r"யாரும் வரவில்லை|வரவில்லை|வரலை|பொய்|மோசம்|ஏமாற்ற\S*|எத்தனை முறை|வெறுப்பா\S*|கோபம்|எரிச்சல்")
# An angry complaint that the delivery did not happen is answered with an apology and help, not the polite close,
# unless it also tells us to go away or uses slurs.
_COMPLAINT = rx(
    r"(?:never|didn't|didnt|did not|doesn't) (?:come|came|show up|turn up|deliver\w*)|no ?one came|nobody came|(?:aaya|aya|aaye|aye|aayi|ayi)\s+(?:hi\s+)?(?:nahi+n?|nai|nhi)|"
    r"(?:nahi+n?|nai|nhi)\s+(?:aaya|aya|aaye|aye|aayi|ayi)|still (?:waiting|not (?:delivered|received))|not (?:delivered|received) yet|kab tak|(?:\d+|two|three|teen|do|kai) (?:baar|bar|times) (?:aaya|aya|came|tried|try|attempt\w*)",
    r"कोई नहीं आया|नहीं आया|नहीं आए|अभी तक नहीं|कब तक",
    r"யாரும் வரவில்லை|வரவில்லை|வரலை|இன்னும் வரவில்லை")
_GO_AWAY = rx(
    r"(?:wasting|waste) (?:my|of) time|leave me alone|(?:don't|dont|stop|do not) (?:disturb|bother|irritat|harass|messag)\w*|go to hell|get lost|shut ?up|bhaad mein|"
    r"(?:pareshan|parshan|tang) (?:mat|na)\w*|dimaa?g\s+(?:mat|na)\w*|message kyu\w*|baa?r[ -]baa?r\s+(?:\w+\s+)?(?:message|msg|call|phone)\w*|"
    r"fuck\w*|shit\w*|bastards?|chutiy\w*|madar\s?chod|b(?:ehen|hen|ahan)\s?chod|bsdk|bhosdi\w*|gaa?ndu?|haraa?m\w*|kutt[ae]|saa?l[ae]|kamin[ae]|scumbags?|a+ss?hole|idiots?|moron|stupid",
    r"परेशान\s+(?:मत|न)\S*|तंग मत|भाड़ में|दिमाग\s+(?:मत|न)\S*|चूतिय\S*|हरामी|हरामखोर|कुत्त\S+|साले|कमीने|बार[- ]बार\s+(?:मैसेज|फोन|कॉल)",
    r"தொல்லை\S*|தொந்தரவு\S*|நாய்\S*|முட்டாள்\S*")
# Back in after STOP. The TMS cannot undo an opt-out, so this only reopens our own chat.
_START = re.compile(r"^\W*(?:(?:please|pls|plz|ok|haan|ha|yes)\s+)?(?:start|unstop|resume|subscribe|restart|opt[ -]?in|स्टार्ट|ஸ்டார்ட்)"
                    r"(?:[\s,.!]+(?:again|messages?|msgs?|karo|kar ?do|kijiye|please|pls|plz|now|fir ?se|phir ?se|dobara|करो|कीजिए|மீண்டும்))*\W*$|"
                    r"^\W*(?:messages?|msgs?|मैसेज)\s+(?:fir ?se|phir ?se|dobara|फिर से|दोबारा)\s+(?:bhejo|bhejiye|shuru karo|chalu karo|भेजो|भेजिए|शुरू करो)\W*$|"
                    r"^\W*(?:fir ?se|phir ?se|dobara|फिर से|दोबारा)\s+(?:shuru|chalu|start|शुरू|चालू)\s*(?:karo|kar do|kijiye|करो|कीजिए|कर दो)?\W*$|"
                    r"^\W*(?:मैसेज\s+)?(?:शुरू|चालू)\s+(?:करो|कीजिए|कर दो)\W*$|^\W*(?:மெசேஜ்\S*\s+)?மீண்டும்\s+(?:அனுப்பு\S*|தொடங்கு\S*)\W*$", re.I)


def wants_start(text: str) -> bool:
    return bool(_START.match(norm(text)))


_NOT_STOP = rx(r"(?:bus|metro|next|last|non)[ -]?stop|stop\s+(?:wasting|being|lying|disturbing|the|by|at|my|calling)")

_ABUSE = rx(
    r"idiots?|jokers?|thieves|thief|chor|liars?|cheat(?:s|ers?)|nikamm[aei]|third class|(?:terrible|horrible|disgusting) (?:service|company|people)|stupid|useless|go to hell|fuck\w*|shit\w*|bastards?|bloody|worst|pathetic|moron|shut ?up|scumbags?|nonsense|rubbish|get lost|a+ss?hole|"
    r"wasting my time|waste of time|leave me alone|(?:don't|dont|stop|do not) (?:disturb|bother|irritat|harass)\w*(?: me)?|"
    r"bekaa?r|bakwaa?s|paa?gal|dimaa?g\s+(?:mat|na|kharab|khara?b)\w*|dimag|chutiy\w*|madar\s?chod|b(?:ehen|hen|ahan)\s?chod|bsdk|bhosdi\w*|gaa?ndu?|haraa?m\w*|"
    r"kutt[ae]|saa?l[ae]|kamin[ae]|nalayak|ghatiya|bewa[kq]oof (?:ho|log|hai)|bhaad mein|(?:pareshan|parshan|tang) (?:mat|na|kar)\w*|baa?r[ -]baa?r\s+(?:\w+\s+)?(?:message|msg|call|phone|pareshan)\w*|"
    r"muttaal?|loosu|loose[- ]?u|naaye|poda|thollai",
    r"निकम्म\S*|चोर|झूठे|थर्ड क्लास|बेकार|बकवास|पागल|दिमाग\s+(?:मत|खराब|न)\S*(?:\s+\S+)?|चूतिय\S*|हरामी|हरामखोर|कुत्त\S+|साले|कमीने|नालायक|घटिया|बेवकूफ|मूर्ख|परेशान\s+(?:मत|न|कर)\S*|तंग मत|भाड़ में|बार[- ]बार\s+(?:मैसेज|फोन|कॉल)",
    r"வேஸ்ட்\S*|பயனற்ற\S*|முட்டாள்\S*|தொல்லை\S*|நாய்\S*|மோசமான\S*|பைத்திய\S*|கேவலமான\S*|தொந்தரவு\S*|வீணடிக்\S*")

_PROMISE = rx(
    r"discounts?|refunds?|cash ?backs?|coupons?|vouchers?|compensat\w+|money back|\d+ ?% ?(?:off|discount|kam)|\d+ ?percent|(?:price|rate|amount|paisa|paise|daam)\s+(?:thoda |kuch )?(?:kam|less|reduce)\w*|"
    r"kam kar\w*|reduce the (?:price|amount)|free (?:delivery|shipping|gift)|(?:delivery|shipping) (?:free|charge\w* (?:hata|maaf|waive|remove)\w*)|waive|paise? (?:wapas|vapas|vaapas)|offer (?:do|dedo|hai kya|milega)|"
    r"any offers?|better price|(?:make|give) (?:it |me )?(?:\w+ )?cheaper|knock off|thallupadi",
    r"छूट|डिस्काउंट|डिस्कॉउंट|रिफंड|रिफ़ंड|पैसे वापस|पैसा वापस|दाम कम|कीमत कम|कूपन|कैशबैक|मुफ्त डिलीवरी|फ्री डिलीवरी|मुआवजा",
    r"தள்ளுபடி|ரீஃபண்ட்|ரீபண்ட்|ரிஃபண்ட்|பணத்தை திரும்ப|பணம் திரும்ப|விலை குறை|விலையை குறை|இலவச|கூப்பன்|கேஷ்பேக்")

# "Hard" cancels name the order; "soft" ones ("don't want", "vendam") can also just reject a proposed day.
_CANCEL_HARD = rx(
    r"cancel(?:l?ed|l?ing|lation)?|(?:never|not|didn't|didnt|did not|haven't|havent|have not|hasn't)\s+(?:\w+\s+)?(?:order|ordered|place|placed|buy|bought)(?: \w+)?|(?:not|isn't|isnt|ain't) (?:my|mine|ours|for me)(?: (?:order|parcel|package))?|"
    r"return (?:it|this|the|order|to|kar\w*)|send (?:it|this) back|take (?:it|this) back|not interested|no longer (?:need|want|required|interested)|(?:don't|dont|do not|not) (?:need|require)d?(?: (?:it|this|the \w+))?(?: any ?more)?|"
    r"changed my mind|reject|refuse[ds]?|stop (?:the )?(?:delivery|order|shipment)|bought (?:it|one|this) (?:elsewhere|already|from)|wrong (?:order|person|number)|"
    r"(?:order|mangaya|mangwaya|manga?ya)\s+(?:hi\s+|to\s+|toh\s+|kabhi\s+)*(?:nahi+n?|nai|nhi)\s*(?:kiya|ki|tha)?|(?:nahi+n?|nai|nhi)\s+(?:order|mangaya|mangwaya)\w*(?: kiya)?|(?:wapas|vapas|vaapas|return)\s+(?:le|bhej|kar|lo|kr)\w*|"
    r"(?:zaroorat|jarurat|zarurat|jaroorat)\s+(?:nahi+n?|nai|nhi)|order pannala|order pannale|order seiyala|cancel pannunga|cancel panunga|thiruppi (?:anuppu|edu|eduthu)\w*|rto",
    r"रद्द|कैंसल|कैंसिल|केंसल|(?:ऑर्डर|आर्डर|ऑडर)\s+(?:\S+\s+)?(?:नहीं|नही)\s*(?:किया|दिया|की)?|(?:नहीं|नही)\s+(?:मंगाया|मंगवाया|मंगाई)|वापस\s+(?:ले|भेज|कर)\S*|लौटा\S*|जरूरत\s+(?:नहीं|नही)",
    r"ரத்து|கேன்சல்|திருப்பி\s+(?:அனுப்பு|எடு|கொண்டு)\S*|(?:ஆர்டர்|ஆடர்)\s+(?:\S+\s+)?(?:செய்யவில்லை|செய்யல\S*|பண்ணல\S*|பண்ணவில்லை|போடல\S*|கொடுக்கவில்லை)|தேவையில்லை|தேவை இல்லை")
_CANCEL_SOFT = rx(
    r"(?:don't|dont|do not|didn't|doesn't|no longer) want|not want\w*|(?:nahi+n?|nai|nhi|ni)\s+(?:chahiye|chaiye|chahie|chahte|lena|lunga|lungi|leni)|(?:chahiye|chaiye|lena)\s+(?:hi\s+)?(?:nahi+n?|nai|nhi)|mat (?:bhej|laa?o|deliver)\w*|"
    r"vendaa?m|venaa?m|vena",
    r"(?:नहीं|नही)\s+(?:चाहिए|चाहिये|लेना|लूंगा|लूंगी|लेनी)|(?:चाहिए|चाहिये)\s+(?:ही\s+)?(?:नहीं|नही)|मत\s+(?:भेज|ला)\S*",
    r"(?:இனி\s+)?வேண்டாம்|வேணாம்|வேண்டா")
_NOT_CANCEL = rx(
    r"(?:don't|dont|do not|not|never|no need to|why|who)\s+(?:\w+\s+){0,2}(?:cancel|return)\w*|cancel\s+(?:mat|na|nahi+n?|nai)\b(?:\s+kar\w*)?|return\s+(?:mat|nahi+n?)|(?:wapas|vapas) (?:mat|nahi+n?)|cancel (?:panna|pannaa?) ?(?:vendam|dheenga|theenga)|cancel (?:kyu|kyun)\w*",
    r"(?:रद्द|कैंसल|कैंसिल|वापस)\s+(?:मत|न|नहीं)\s*\S*",
    r"(?:ரத்து|கேன்சல்)\s+(?:செய்யாதீர்கள்|செய்யாதீங்க|செய்ய வேண்டாம்|பண்ணாதீங்க|பண்ண வேண்டாம்)|திருப்பி அனுப்ப(?:ாதீர்கள்|ாதீங்க| வேண்டாம்)")
_NOT_ORDERED = rx(
    r"(?:never|not|didn't|didnt|did not|haven't|havent|have not)\s+(?:\w+\s+)?(?:order|ordered|place|placed)|(?:not|isn't|isnt|ain't) (?:my|mine|ours|for me)|wrong person|order\s+(?:hi\s+|toh?\s+)*(?:nahi+n?|nai|nhi)|(?:nahi+n?|nai|nhi)\s+(?:order|mangaya)\w*|order pannal[ae]",
    r"(?:ऑर्डर|आर्डर|ऑडर)\s+(?:\S+\s+)?(?:नहीं|नही)|(?:नहीं|नही)\s+मंगाया", r"(?:ஆர்டர்|ஆடர்)\s+(?:\S+\s+)?(?:செய்யவில்லை|செய்யல|பண்ணல|பண்ணவில்லை|போடல)")
_FAMILY_ORDERED = rx(
    r"(?:brother|bro|sister|wife|husband|son|daughter|mother|mom|mum|father|dad|friend|cousin|bhai|bhaiya|behen|didi|biwi|patni|pati|beta|bete|beti|mummy|papa|maa|roommate|family)(?:\s+\w+){0,3}\s+(?:ordered|placed|bought|order kiya|kiya|mangaya|mangwaya|mangaya tha|order panni\w*)",
    r"(?:भाई|बहन|पत्नी|पति|बेटे|बेटी|मम्मी|पापा|मां|दोस्त|घरवालों)(?:\s+\S+){0,3}\s+(?:किया|मंगाया|मंगवाया|दिया)",
    r"(?:தம்பி|அண்ணன்|அண்ணா|தங்கை|அக்கா|மனைவி|கணவர்|மகன்|மகள்|அம்மா|அப்பா|நண்பர்)(?:\s+\S+){0,2}\s+(?:ஆர்டர்|போட்ட|செய்த|வாங்கி)\S*")
_PREPAID = rx(
    r"upi|g ?pay|google ?pay|phone ?pe|pay ?tm|bhim|net ?banking|pre ?paid|qr(?: code)?|(?:debit|credit) card|payment link|pay(?:ment)? (?:\w+\s+){0,2}(?:online|now|link)|link (?:bhej|send|do|dedo|de do|anuppu)\w*|(?:send|share|give) (?:me )?(?:a |the |payment )*link|"
    r"online (?:pay\w*|payment|transfer|kar\w*|se|de d\w*|dunga|dungi|panren|panlaam\w*|mode)|pay (?:by|via|through|with) (?:card|online)|pay online|pay(?:ment)? digitally",
    r"ऑनलाइन|आनलाइन|यूपीआई|यूपीआइ|गूगल पे|फोनपे|फोन पे|पेटीएम|(?:पेमेंट|भुगतान)\s+(?:लिंक|का लिंक)|लिंक\s+भेज\S*|प्रीपेड|क्यूआर",
    r"ஆன்லைன\S*|யூபிஐ|யு\.?பி\.?ஐ|ஜிபே|கூகுள் பே|போன்பே|பேடிஎம்|லிங்க்\S*|ப்ரீபெய்ட்|கார்டு மூலம்")
_NOT_PREPAID = rx(
    r"(?:don't|dont|do not|no|not|can't|cant|cannot|never|without)\s+(?:\w+\s+){0,3}(?:upi|online|g ?pay|prepaid|link|card)|(?:upi|online|g ?pay|prepaid|link)(?:\s+\w+){0,3}\s+(?:nahi+n?|nai|nhi|mat|illa|vendam|vendaam|mudiyathu)|"
    r"(?:order(?:ed)?|bought|shopping)\s+(?:\w+\s+){0,2}online|online\s+(?:order|shopping|mangaya)\w*",
    r"(?:ऑनलाइन|यूपीआई|यूपीआइ|लिंक)(?:\s+\S+){0,3}\s+(?:नहीं|नही|मत)\S*|ऑनलाइन\s+(?:ऑर्डर|मंगाया)", r"(?:ஆன்லைன\S*|யூபிஐ|லிங்க்\S*)(?:\s+\S+){0,2}\s+(?:வேண்டாம்|இல்லை|முடியாது)")
_CASH = rx(r"(?:pay|give|dunga|keep|have|arrange|ready|rakh\w*|will pay)?\s*(?:cash|cod|nakad)\s+(?:\w+\s+){0,2}(?:ready|now|hai|dunga|dungi|dedunga|arranged|available|rakh\w*|only|on delivery|hi)|(?:have|arranged|keep|got|with) (?:the )?cash|pay (?:by |in )?cash|cash ready",
           r"(?:नकद|कैश)\s+(?:\S+\s+){0,2}(?:तैयार|है|दूंगा|दूंगी|रखूंगा|ही)", r"(?:பணம்|கேஷ்)\S*\s+(?:\S+\s+)?(?:தயார்|இருக்கு|ரெடி)\S*")
_NO_CASH = rx(r"(?:no|not|don't|dont|didn't|didnt|without)\s+(?:\w+\s+){0,2}(?:cash|cod)|(?:cash|cod)\s+(?:\w+\s+)?(?:nahi+n?|nai|nhi|illa|illai)", r"(?:नकद|कैश)\s+(?:\S+\s+)?(?:नहीं|नही)", r"(?:பணம்|கேஷ்)\S*\s+(?:\S+\s+)?இல்ல\S*")
_WANT = rx(
    r"(?:i|we) (?:do |still |really )*(?:want|need)|still want|want (?:it|this|the|my)|(?:re)?deliver(?:y)?|re-?attempt|re-?schedule|re-?send|send (?:it|again|the|my)|bring (?:it|again)|come (?:again|back|tomorrow|on|in)|try again|once more|keep (?:it|the order)|will (?:accept|receive|take|collect)|"
    r"chahiye|chaiye|chahie|bhej ?(?:do|dena|dijiye|dijiyega|dijie|na|wa)\w*|bhejo|bhijwa\w*|le ?lunga|le ?lungi|aa ?ja\w*|aana|aao|aaiye|le ?aa\w*|laa?o|dobara|phir se|deliver kar\w*|de ?do|de ?dena|de ?jaa?\w*|venum|vendum|venu|anuppu\w*|anupu\w*|vaanga|kondu ?vaa\w*|kudunga",
    r"चाहिए|चाहिये|भेज\S*|भिजवा\S*|आ जा\S*|आइए|आना|आओ|ले आ\S*|ला\s?(?:दीजिए|दो|ओ)|दोबारा|डिलीवर\S*|डिलीवरी|दे दीजिए|दे दो|ले लूंगा|ले लूंगी|दे जा\S*",
    r"வேண்டும்|வேணும்|வேண்டு|அனுப்பு\S*|அனுப்பி\S*|வாருங்கள்|வாங்க|வரலாம்|வரவும்|வரட்டும்|கொண்டு வா\S*|டெலிவரி|கொடுங்க\S*|தாருங்கள்|வாங்கிக்\S*")
_HUMAN = rx(
    r"(?:talk|speak|connect|chat)\s+(?:me )?(?:to|with)\s+(?:\w+\s+){0,3}(?:human|person|agent|someone|somebody|executive|manager|supervisor|representative|team|support|care)|(?:real|actual|live) (?:human|person|agent)|human|customer (?:care|support|service)|"
    r"call me(?! (?:before|when|on arrival|once|while|after reach))|(?:give|need) (?:me )?(?:a )?(?:call|agent|manager)|help(?: ?me)?|manager|supervisor|executive|agent|complaint|"
    r"(?:kisi|insaan|aadmi|manager|agent|customer care)(?:\s+\w+){0,2}\s+(?:se )?baat\w*|baat kar(?:ni|wa|ao|na)\w*|(?:mujhe )?(?:call|phone) (?:karo|kijiye|kariye|karwao)(?! (?:aane|pehle))|pesanum|call pannunga",
    r"(?:किसी|इंसान|आदमी|मैनेजर|एजेंट)(?:\s+\S+){0,2}\s+(?:से\s+)?बात\S*|बात कर(?:नी|ना|वा)\S*|कस्टमर केयर|(?:मुझे )?(?:कॉल|फोन) (?:करो|कीजिए|करिए|करें)|मदद|शिकायत",
    r"(?:மனிதர|யாரிடமாவது|மேனேஜர்|ஏஜென்ட்|கஸ்டமர் கேர்)\S*|பேச வேண்டும்|பேசணும்|(?:கால்|போன்|அழை)\s*(?:பண்ணுங்க|செய்யுங்கள்|யுங்கள்)|உதவி|புகார்")
_CALL_FIRST = rx(r"(?:call|phone|ring)\s+(?:me\s+)?(?:before|when|on arrival|once|first)|(?:call|phone) kar ?ke|(?:aane|ane) se pehle (?:call|phone)\w*|pehle (?:call|phone)",
                 r"(?:फोन|कॉल) कर\s?के|(?:आने से पहले|पहले) (?:फोन|कॉल)\S*", r"(?:வருவதற்கு|வரும்) முன்\S* (?:கால்|போன்|அழை)\S*")
_RECEIVED = rx(r"(?:already|have|got) (?:\w+\s+)?(?:received|got|delivered)(?! (?:the |a |your )?(?:call|message|msg))|already (?:deliver|receiv)\w*|(?:mil|mila|deliver ho|aa) (?:gaya|chuka|gayi)(?: hai)?|received (?:it|the (?:order|parcel|package))|kidaichiduchu|vandhuduchu",
               r"(?:मिल|आ|डिलीवर हो) (?:गया|चुका|गई)", r"கிடைத்துவிட்டது|கிடைச்சிடுச்சு|வந்துவிட்டது|பெற்றுவிட்டேன்")
_PAID = rx(r"already paid|paid (?:already|online)|(?:i|have) paid|payment (?:done|already|kar di\w*|ho gay\w*|kar diya)|pay kar (?:diya|chuka)|paise? de (?:diy|chuk)\w*", r"(?:पेमेंट|भुगतान) (?:कर दिया|हो गया|कर चुका)|पैसे दे (?:दिए|चुका)", r"பணம் (?:கட்டி|செலுத்தி)\S*")
_OFFTOPIC = rx(
    r"cricket|ipl|football|match(?:es)?|score|weather|mausam|movies?|film|songs?|gaana|jokes?|news|recipe|election|politics|stock market|bitcoin|homework|who won|kaun jeeta|(?:good|accha|acha|best|nalla) (?:phone|mobile|laptop|restaurant)|recommend|suggest|chatgpt|poem|capital of|prime minister|horoscope",
    r"मैच|क्रिकेट|स्कोर|मौसम|फिल्म|गाना|चुटकुला|समाचार|राजनीति|अच्छा (?:फोन|मोबाइल)|कौन जीता", r"மேட்ச்|மாட்ச்|கிரிக்கெட்|ஸ்கோர்|வானிலை|படம்|பாட்டு|ஜோக்|நல்ல (?:போன்|மொபைல்)|யார் ஜெயித்த\S*")
_Q_WHO = rx(
    r"who (?:is|are|r) (?:this|you|u)|which (?:order|product|item|parcel|company|brand)|what (?:order|product|item|parcel|is this|is it|did i)|kaun (?:ho|hai|bol|sa)\w*|kaunsa|kon ho|kya (?:order|saman|samaan|item|product|hai yeh|hai ye)|kiska order|(?:yeh|ye) kya hai|is this (?:a )?(?:scam|fraud|spam|genuine|real)|fraud|scam|fake|enna order|yaaru|endha order",
    r"कौन (?:हो|है|हैं|बोल|सा)\S*|कौनसा|कौन सा|क्या (?:ऑर्डर|सामान) है|किसका ऑर्डर|धोखा|फ्रॉड", r"யார் (?:நீங்கள்|நீங்க|இது|பேசுவது)|நீங்கள் யார்|எந்த (?:ஆர்டர்|பொருள்)|என்ன (?:ஆர்டர்|பொருள்)|மோசடி")
_Q_AMOUNT = rx(r"how much|what(?:'s| is) the (?:amount|price|cost|total)|kitn[ae] (?:paisa|paise|dena|hai|rupaye|rupees|amount|ka)|amount (?:kitna|kya|\?)|evlo|evvalavu", r"कितन[ाे] (?:पैसा|पैसे|देना|है|रुपये|का|रुपए)", r"எவ்வளவு")
_Q_WHERE = rx(r"where(?: is|'s)? (?:my|the) (?:order|parcel|package|delivery)|when (?:will|is|are|would|can)|kab (?:aayega|aaega|ayega|milega|aaoge|tak|aa)\w*|kahan hai|track\w*|status|eppo", r"कब (?:आएगा|मिलेगा|तक|आओगे|आएगी)|कहां है", r"எப்போ\S*|எங்கே")
_LATER = rx(r"(?:tell|inform|message|msg|let) (?:you )?(?:\w+ )?later|not now|busy (?:right )?now|(?:abhi|filhaal) busy|baad mein (?:bata|baat|bol)\w*|(?:i'll|i will) (?:check|confirm|let you know|get back)|give me (?:some )?time|appuram solren|(?:let me|i'll) (?:think|check)",
            r"बाद में (?:बता|बात)\S*|अभी व्यस्त", r"பிறகு சொல்\S*|அப்புறம் சொல்\S*")
_THANKS = rx(r"thanks?(?: you)?|thank ?u|thx|ty|dhanyavaa?d|shukriya|nandri|great|cool|nice|perfect|awesome", r"धन्यवाद|शुक्रिया", r"நன்றி")
_GREET = rx(r"hi+|hello+|hey+|hlo|namaste|namaskar|vanakkam|good (?:morning|afternoon|evening|night|day)|ram ram", r"नमस्ते|नमस्कार|हैलो|शुभ (?:प्रभात|संध्या)", r"வணக்கம்|(?:காலை|மாலை|மதிய) வணக்கம்")
_YES = rx(
    r"yes+|yess+|yep|yeah|yup|ya+|y|ok|okay|okey|okk+|k|correct|right|sure|confirm(?:ed)?|done|absolutely|definitely|of course|go ahead|fine|works?|perfect|sounds good|agreed?|"
    r"haa+n?|han|haan ?ji|ha|ji|theek|thee?k|thik|sahi|bilkul|pakka|chalega|chalegi|zaroor|jaroor|aamaa?m?|aam|seri|sari|correct ?dhaan|ok ?va",
    r"हां|हा|जी|सही|ठीक|बिल्कुल|बिलकुल|पक्का|चलेगा|जरूर|ओके|कन्फर्म", r"ஆம்|ஆமாம்|ஆமா|சரி|ஓகே|உறுதி")
_NO = rx(r"no+|nope|nah|not|wrong|incorrect|galat|nahi+n?|nai|nhi|naa|mat|illai|illa|thappu|thavaru|don't|dont|change", r"नहीं|नही|ना|गलत|मत|बदल\S*", r"இல்லை|இல்ல|தவறு|தப்பு|வேண்டாம்|மாற்ற\S*")
_YES_NEGATED = rx(r"(?:not|isn't|isnt|nahi+n?|nai|nhi)\s+(?:\w+\s+)?(?:ok|okay|correct|right|sure|fine|sahi|theek|thik|confirm\w*)|(?:ok|correct|right|sahi|theek|thik)\s+(?:nahi+n?|nai|nhi|illa|illai)",
                  r"(?:सही|ठीक)\s+(?:नहीं|नही)|(?:नहीं|नही)\s+(?:सही|ठीक)", r"சரி\s*(?:இல்லை|யில்லை|யல்ல)|சரியில்லை")
_NO_PROBLEM = rx(r"no (?:problem|issues?|worries|changes?|need to change|doubt)|(?:koi )?(?:problem|dikkat|baat) (?:nahi+n?|nai|nhi)|why not|not a problem", r"कोई (?:बात|दिक्कत|परेशानी) नहीं", r"பரவாயில்லை|பிரச்சனை இல்லை")
# "nahi nahi, sahi hai" waves a worry away; it does not negate the "sahi" that follows.
_DOUBLE_NO = re.compile(r"\b(?:nahi+n?|nai|no)[ ,]+(?:nahi+n?|nai|no)[ ,]+(?=(?:\w+ )?(?:sahi|theek|thik|correct|right|ok|fine)\b)|(?:नहीं|नही)[ ,]+(?:नहीं|नही)[ ,]+(?=सही|ठीक)", re.I)
_ADDRESS_OK = rx(r"(?:address|location|pata) (?:is |to |toh |bilkul )*(?:correct|right|same|fine|ok|sahi|theek|thik)(?! (?:nahi+n?|nai|nhi|illa))|same address|(?:nothing|no) (?:wrong|issue|problem) with (?:the |my )?address|usi (?:address|pate)|address seri",
                 r"पता (?:\S+\s)?(?:सही|ठीक) (?:है|हैं)|उसी पते|वही पता", r"முகவரி (?:\S+\s)?சரி(?!யில்லை|யல்ல| இல்லை)|அதே முகவரி")
_ADDRESS_TALK = rx(r"address|location|landmark|pin ?code|house no|pata|muk?havari|moved|shifted|different place|another place", r"पता|पते|पिनकोड|पिन कोड|मकान", r"முகவரி|பின்கோடு|விலாசம்")

# ---------------------------------------------------------------- days and slots
_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "ten": 10, "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "das": 10, "couple of": 2, "few": 3,
        "rendu": 2, "moonu": 3, "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "दस": 10, "ஒரு": 1, "இரண்டு": 2, "ரெண்டு": 2, "மூன்று": 3, "மூணு": 3, "நான்கு": 4, "ஐந்து": 5, "பத்து": 10}
_NUM = {norm(k): v for k, v in _NUM.items()}
_NUMRX = "|".join(sorted(map(re.escape, _NUM), key=len, reverse=True))

_DAYS: list[tuple[re.Pattern, object]] = [
    (rx(r"day after (?:tomm?orr?ow|tmrw?|tom)|day aft(?:er)? tomm?orr?ow|overmorrow|parso+n?|parsu|parson|naalai ?ma?ru ?naal\w*|na+la+na+iku+|naalaikku? ?marunaal", r"परसों|परसो", r"நாளை\s?மறுநாள்|நாளை\s?மறுதினம்|நாளைக்கு\s?மறுநாள்|நாளன்னைக்கு|நாளான்னைக்கு|மறுநாள்"), 2),
    (rx(r"narso+n?|tarso+n?", r"नरसों|तरसों"), 3),
    (rx(r"tomm?orr?ow|tomm?oro|tmrw?|tmw|2moro|kal|kl|naalai|naalaikku?|nalaiku?|naalaiki", r"कल", r"நாளை\S*"), 1),
    (rx(r"today|tonight|2day|aaj|aj|innaikk?u|indru|inniku", r"आज", r"இன்று|இன்னைக்கு|இன்னிக்கு"), 0),
    (rx(r"mon(?:day)?|som(?:v|w)aa?r|thingal", r"सोमवार", r"திங்கள்\S*|திங்கட்\S*"), "wd0"),
    (rx(r"tue(?:s|sday)?|mangal(?:v|w)?aa?r?|sevvai|chevvai", r"मंगलवार|मंगल", r"செவ்வாய்\S*"), "wd1"),
    (rx(r"wed(?:nesday)?|budh?(?:v|w)?aa?r?|budhan", r"बुधवार|बुध", r"புதன்\S*"), "wd2"),
    (rx(r"thu(?:r|rs|rsday)?|guru(?:v|w)aa?r|brihaspati(?:v|w)aa?r|v(?:ee|i)r(?:v|w)aa?r|viyazhan", r"गुरुवार|गुरूवार|बृहस्पतिवार|वीरवार", r"வியாழன்\S*|வியாழக்\S*"), "wd3"),
    (rx(r"fri(?:day)?|shukra?(?:v|w)aa?r|jumma|velli", r"शुक्रवार", r"வெள்ளி\S*"), "wd4"),
    (rx(r"sat(?:urday)?|shani(?:v|w)aa?r|sani", r"शनिवार", r"சனி\S*"), "wd5"),
    (rx(r"sun(?:day)?|itt?(?:v|w)aa?r|ravi(?:v|w)aa?r|nyayiru|sandey", r"रविवार|इतवार|संडे", r"ஞாயிறு\S*|ஞாயிற்று\S*"), "wd6"),
    (rx(r"week ?ends?", r"वीकेंड", r"வார இறுதி\S*"), "wd5"),
    (rx(r"next (?:week|month|year)|(?:agle|agli|aglay) (?:hafte|haftey|mahine|week)|month end|after (?:a|one|1) (?:week|month)|adutha (?:vaaram|maasam)|(?:ek|1) hafte? (?:baad|ke baad)|\d+ (?:weeks?|months?|hafte|mahine)", r"अगले (?:हफ्ते|महीने|सप्ताह)|(?:एक|दो) (?:हफ्ते|महीने) बाद", r"அடுத்த (?:வாரம்|மாதம்)"), "far"),
]
_IN_DAYS = re.compile(rf"(?:(?:in|after|within)\s+)?(?<![\w\u0900-\u0bff])(\d{{1,2}}|{_NUMRX})\s*(?:-\s*)?(?:days?|din|naal|दिन|நாட்கள்|நாள்|நாட்களுக்கு|நாளைக்கு)(?:\s*(?:later|baad|ke baad|mein|me|kazhichu|बाद|के बाद|में|கழித்து|பிறகு))?", re.I)
_MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}
_DATE_PATTERNS = [
    re.compile(r"(?<!\d)(20\d\d)-(\d{1,2})-(\d{1,2})(?!\d)"),
    re.compile(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?\s*(?:of\s+)?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", re.I),
    re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(\d{1,2})(?:st|nd|rd|th)?(?!\d)", re.I),
    re.compile(r"(?<![\d/])(\d{1,2})[/.-](\d{1,2})(?:[/.-](?:20)?\d\d)?(?![\d/])"),
    re.compile(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th|\s*(?:tarikh|tareekh|tarik|date|theethi|तारीख|ஆம் தேதி|தேதி))(?![a-z\d])", re.I),
]
_SLOT_WORDS = [
    (rx(r"morn(?:ing)?s?|mrng|mornin|subah|subha|subeh|savere|sawere|kaala?i(?:la|yil)?|before (?:noon|lunch|12)|fore ?noon|first half|early|a\.?m\.? slot", r"सुबह|सवेरे|सबेरे|प्रातः", r"காலை\S*|காலையில்"), "morning"),
    (rx(r"after ?noo?n|aftrnoon|aftnoon|noon|mid ?day|second half|(?:after )?lunch(?: ?time)?|d[ou]p+[ae]?h[ae]?r|dopah?ar|dophar|dopher|ma(?:dh|th)iya+m|ma(?:dh|th)iyanam", r"दोपहर|दुपहर|दोपहर", r"மதிய\S*|பிற்பகல்\S*|நண்பகல்\S*"), "afternoon"),
    (rx(r"even(?:ing)?s?|evng|evenin|eve|tonight|night|late|sha+m|shyam|raat|maala?i(?:yil|la)?|saa?yang?a?laa?m|saayandhiram|iravu|nit?e", r"शाम|सायं|रात|संध्या", r"மாலை\S*|சாயங்கால\S*|சாயந்திர\S*|இரவு\S*"), "evening"),
]
_TIME = re.compile(r"(before\s+|until\s+|till\s+)?(?<![\d:])(\d{1,2})(?:[:.](\d\d))?\s*(a\.?m\.?|p\.?m\.?|baje|bje|bajey|o'?\s?clock|बजे|மணி|mani)(?![a-z])", re.I)
_ANY_SLOT = rx(r"any ?time|any slot|whenever|kabhi bhi|koi bhi (?:time|slot|samay)|kisi bhi (?:time|samay)|all day|whole day|full day|din bhar|poora din|eppo venaalum|eppovenalum", r"कभी भी|किसी भी (?:समय|टाइम)|कोई भी (?:समय|टाइम)|पूरे दिन|दिन भर", r"எப்போது வேண்டுமானாலும்|எப்போ வேணாலும்|எந்த நேரமும்|எந்த நேரத்தில\S*")
_ASAP = rx(r"asap|as soon as possible|earliest|jaldi(?: se jaldi)?|jitni jaldi|soon|urgent(?:ly)?|immediately|(?:deliver|bring|come) (?:\w+ )?(?:right )?now|abhi (?:bhej|aa|la|de do)\w*|seekiram", r"जल्दी|जल्द", r"சீக்கிரம்|விரைவில்|உடனே|அவசரம்")
_NEG = rx(r"not|no|don't|dont|can't|cant|cannot|won't|wont|isn't|never|except|unavailable|nahi+n?|nai|nhi|mat|illa|illai|vendam|vendaam|venam|mudiyathu|mudiyadhu", r"नहीं|नही|मत|न", r"வேண்டாம்|இல்லை|இல்ல|முடியாது|வேணாம்|வராதீர்கள்|வராதீங்க|இருக்க மாட்டேன்")
_PAST = rx(r"tha|thi|the|aaya tha|gaya tha|gayi thi|kiya tha", r"था|थी|थे", r"இருந்தேன்|வந்தீர்கள்")
_CLAUSE = re.compile(r"[,;!?\n]+|\.(?=\s|$)|\s+(?:but|lekin|magar|instead|rather|aana ab|लेकिन|मगर|ஆனால்)\s+", re.I)
_OR = rx(r"or|ya|yaa|illa(?:na)?", r"या", r"அல்லது")


@dataclass
class Understanding:
    lang: str | None = None
    stop: bool = False
    abuse: bool = False
    yes: bool = False
    no: bool = False
    cancel: bool = False
    not_ordered: bool = False
    prepaid: bool = False
    cash: bool = False
    want: bool = False
    promise: bool = False
    human: bool = False
    received: bool = False
    paid: bool = False
    offtopic: bool = False
    later: bool = False
    thanks: bool = False
    greeting: bool = False
    call_first: bool = False
    phone: bool = False                # the customer gave a phone number
    outside_hours: bool = False        # asked for a time before 9 am or after 8 pm
    upset: bool = False                # frustrated (not abusive): say sorry once
    phone_only: bool = False           # ... and wrote nothing else
    address_ok: bool = False
    address_talk: bool = False
    question: str | None = None        # who | amount | where
    day: date | None = None
    day_problem: str | None = None     # sunday | far | past
    day_asked: date | None = None
    day_rejected: bool = False
    slot: str | None = None
    slot_rejected: str | None = None
    any_slot: bool = False
    address: dict = field(default_factory=dict)
    source: str = "rules"

    @property
    def schedule(self) -> bool:
        return bool(self.day or self.slot or self.day_problem or self.any_slot)

    @property
    def actionable(self) -> bool:
        return bool(self.schedule or self.address or self.cancel or self.prepaid or self.want or self.cash or self.address_ok or self.day_rejected)

    @property
    def understood(self) -> bool:
        return self.phone or self.understood_besides_phone

    @property
    def understood_besides_phone(self) -> bool:
        return self.actionable or any((self.stop, self.abuse, self.yes, self.no, self.promise, self.human, self.received, self.paid, self.offtopic,
                                       self.later, self.thanks, self.greeting, self.question, self.address_talk, self.call_first, self.upset))


def allowed_days(now: datetime) -> list[date]:
    """Bookable dates: today (while a slot is left) to 3 days ahead, never a Sunday."""
    days = [now.date() + timedelta(days=i) for i in range(MAX_AHEAD + 1)]
    return [d for d in days if d.weekday() != 6 and slots_for(d, now)]


def slots_for(d: date, now: datetime) -> list[str]:
    return [s for s in SLOTS if d != now.date() or now.hour < SLOT_CUTOFF[s]]


def _resolve(value, now: datetime) -> tuple[date | None, str | None, date | None]:
    today = now.date()
    if value == "far":
        return None, "far", None
    if isinstance(value, str) and value.startswith("wd"):
        d = today + timedelta(days=(int(value[2:]) - today.weekday()) % 7)
        if d == today and not slots_for(d, now):
            d += timedelta(days=7)
    elif isinstance(value, int):
        d = today + timedelta(days=value)
    else:
        d = value
    if d < today:
        return None, "past", d
    if d.weekday() == 6 and (d - today).days < 7:
        return None, "sunday", d
    if (d - today).days > MAX_AHEAD:
        return None, "far", d
    return d, None, d


def _find_days(t: str, now: datetime, numeric: bool) -> list[tuple[int, int, object]]:
    found, buf = [], t

    def blank(m):
        nonlocal buf
        buf = buf[:m.start()] + "\u0001" * (m.end() - m.start()) + buf[m.end():]

    if numeric:
        for i, p in enumerate(_DATE_PATTERNS):
            for m in list(p.finditer(buf)):
                g, today = m.groups(), now.date()
                try:
                    if i == 0:
                        d = date(int(g[0]), int(g[1]), int(g[2]))
                    else:
                        if i == 1:
                            day, month = int(g[0]), _MONTHS[g[1].lower()[:3]]
                        elif i == 2:
                            day, month = int(g[1]), _MONTHS[g[0].lower()[:3]]
                        elif i == 3:
                            day, month = int(g[0]), int(g[1])
                        else:
                            day, month = int(g[0]), today.month
                            if day < today.day:
                                month = month % 12 + 1
                        d = date(today.year, month, day)
                        if (today - d).days > 180 or (i == 4 and d < today):
                            d = date(today.year + 1, month, day)
                except ValueError:
                    continue
                found.append((m.start(), m.end(), d))
                blank(m)
        for m in list(_IN_DAYS.finditer(buf)):
            n = m.group(1).lower()
            found.append((m.start(), m.end(), int(n) if n.isdigit() else _NUM[n]))
            blank(m)
    for p, value in _DAYS:
        for m in list(p.finditer(buf)):
            found.append((m.start(), m.end(), value))
            blank(m)
    return sorted(found, key=lambda f: f[0])


# "after 5", "around 2": a bare hour, only when nothing follows that makes it a count, a price or an address.
_BARE_HOUR = re.compile(r"\b(after|around|about|by|at|before|post|till)\s+(\d{1,2})(?=\s*(?:$|[,.!?;](?!\d)|(?:tomorrow|today|on|please|plz|pls|only|is|works|would|will|if|and|or|ish|onwards?)\b))", re.I)


def _find_slots(t: str, numeric: bool, hours: list | None = None) -> list[tuple[int, int, str]]:
    found = []
    for p, s in _SLOT_WORDS:                 # "before noon" is taken as morning before "noon" can match
        found += [(m.start(), m.end(), s) for m in p.finditer(t)]
        t = p.sub(lambda m: "\u0001" * len(m.group()), t)
    if numeric and not found:
        for m in _TIME.finditer(t):
            hour, unit = int(m.group(2)), (m.group(4) or "").lower().replace(".", "")
            if hour > 23:
                continue
            if unit == "pm" and hour < 12:
                hour += 12
            elif unit not in ("am", "pm") and 1 <= hour <= 6:
                hour += 12
            if m.group(1):
                hour -= 1
            if hours is not None:
                hours.append(hour)
            found.append((m.start(), m.end(), "morning" if hour < 12 else "afternoon" if hour < 16 else "evening"))
        if not found:
            for m in _BARE_HOUR.finditer(t):
                hour = int(m.group(2))
                if not 1 <= hour <= 12:
                    continue
                hour += 12 if hour <= 7 else 0       # nobody asks for a 5 am courier
                hour -= m.group(1).lower() in ("before", "till", "by")
                if hours is not None:
                    hours.append(hour)
                found.append((m.start(), m.end(), "morning" if hour < 12 else "afternoon" if hour < 16 else "evening"))
    return sorted(found)


def _negated(clause: str, start: int, end: int, others: list[tuple[int, int]]) -> bool:
    """Is the day/slot at start:end rejected ("kal nahi", "not tomorrow", "kal main nahi rahunga")?"""
    after_end = min((s for s, _ in others if s >= end), default=len(clause))
    before_start = max((e for _, e in others if e <= start), default=0)
    after, before = clause[end:after_end], clause[before_start:start]
    m = _NEG.search(after)
    if m and len(after[:m.start()].split()) <= 5:
        # "tomorrow is not a problem", "kal koi dikkat nahi"
        return not _NO_PROBLEM.search(after)
    if _PAST.search(after) and not re.search(r"[a-z]*(?:tomorrow|today)", clause[start:end], re.I):
        return True
    m = None
    for m in re.finditer(r"(?:^|\s)(not|don't|dont|can't|cant|cannot|won't|wont|except|never|no,?)\s", " " + before + " ", re.I):
        pass
    return bool(m and len(before[max(m.end() - 1, 0):].split()) <= 3)


_NIGHT = rx(r"raat|night|late night|midnight", r"रात", r"இரவு")


def _clock_hours(t: str) -> list[int]:
    """Explicit clock times in the text ("10 baje", "7 pm", "before 9 am"), as 24-hour hours. Read even when a slot word
    ("raat", "subah") already decided the slot, so the reply can say when couriers actually come."""
    out = []
    for m in _TIME.finditer(t):
        hour, unit = int(m.group(2)), (m.group(4) or "").lower().replace(".", "")
        if hour > 23:
            continue
        if unit == "pm" and hour < 12:
            hour += 12
        elif unit not in ("am", "pm") and (1 <= hour <= 6 or (hour <= 11 and re.search(r"raat|night|shaam|evening|रात|शाम|இரவு|மாலை", t, re.I))):
            hour += 12
        out.append(hour - 1 if m.group(1) else hour)
    return out


def _schedule(t: str, now: datetime, u: Understanding, numeric: bool = True) -> None:
    days, slots, neg_day, neg_slot, hours = [], [], [], [], []
    pos = 0
    for m in [*_CLAUSE.finditer(t), None]:
        clause = t[pos:m.start()] if m else t[pos:]
        pos = m.end() if m else pos
        if not clause.strip():
            continue
        ds, ss = _find_days(clause, now, numeric), _find_slots(clause, numeric, hours)
        for s, e, v in ds:
            (neg_day if _negated(clause, s, e, [(a, b) for a, b, _ in ds if a != s]) else days).append((v, bool(_OR.search(clause))))
        for s, e, v in ss:
            (neg_slot if _negated(clause, s, e, [(a, b) for a, b, _ in ss if a != s]) else slots).append((v, bool(_OR.search(clause))))
    if not days and neg_day and slots:
        days = neg_day[-1:]             # "kal subah nahi, shaam ko": same day, other slot
    elif not days and neg_day:
        u.day_rejected = True
    if days:
        value = days[0][0] if days[0][1] else days[-1][0]
        u.day, u.day_problem, u.day_asked = _resolve(value, now)
    if slots:
        u.slot = slots[0][0] if slots[0][1] else slots[-1][0]
        u.outside_hours = any(h < OPEN_HOUR or h >= CLOSE_HOUR for h in hours + _clock_hours(t)) or bool(_NIGHT.search(t))   # nearest slot, and we say so
    elif neg_slot:
        u.slot_rejected = neg_slot[-1][0]
    if _ANY_SLOT.search(t):
        u.any_slot = True
    if not days and not u.day_rejected and _ASAP.search(t):
        u.day = next((d for d in allowed_days(now) if d > now.date()), None)
        u.any_slot = u.any_slot or not u.slot


def analyze(text: str, now: datetime, *, expect_address: bool = False, expect: str | None = None) -> Understanding:
    """expect: 'pincode' | 'landmark' | 'line1' when the last question asked for exactly that."""
    from .address import extract_address  # local import: address.py uses norm/rx from here

    t = norm(text)
    u = Understanding(lang=detect_language(text))
    if not t:
        return u
    has = lambda p: bool(p.search(t))  # noqa: E731

    shouted = re.search(r"(?<![A-Za-z])STOP(?![A-Za-z])", t) and (not t.isupper() or len(t.split()) <= 4)
    if has(_STOP_MSG) or _STOP_WORD.match(t) or _STOP_BARE.match(t) or (shouted and not has(_NOT_STOP)):
        u.stop = True
        return u
    if _PHONE.search(t):
        u.phone = True
        t = re.sub(r"\s+", " ", _NUMBER_WORDS.sub(" ", _PHONE.sub(" ", t))).strip()
        if not t:
            u.phone_only = True
            return u

    u.address = extract_address(t, expect_address=expect_address, expect=expect)
    rest = u.address.pop("rest", t) if u.address else t      # text that is not part of the address
    is_addr = bool(u.address)
    scan = _GREET.sub(" ", rest)
    r = lambda p: bool(p.search(rest))  # noqa: E731

    u.abuse, u.promise = r(_ABUSE), r(_PROMISE)
    u.upset = r(_UPSET) or bool(re.search(r"[!?]{3,}", rest))
    if u.abuse and r(_COMPLAINT) and not r(_GO_AWAY):
        u.abuse, u.upset = False, True
    _schedule(scan, now, u, numeric=not is_addr)
    u.prepaid = r(_PREPAID) and not r(_NOT_PREPAID)
    u.cash = r(_CASH) and not u.prepaid and not r(_NO_CASH)
    family = r(_FAMILY_ORDERED)
    if not r(_NOT_CANCEL) and not family:
        without_refund = _PROMISE.sub(" ", rest)
        hard, soft = bool(_CANCEL_HARD.search(without_refund)), bool(_CANCEL_SOFT.search(without_refund))
        rejects_day_only = u.day or u.slot or u.day_rejected or u.day_problem
        u.cancel = hard or (soft and not rejects_day_only and not u.prepaid and not r(_NOT_PREPAID))
    u.not_ordered = u.cancel and r(_NOT_ORDERED)
    u.want = (r(_WANT) or family or r(_NOT_CANCEL)) and not u.cancel
    u.call_first = r(_CALL_FIRST)
    u.human = r(_HUMAN) and not u.call_first
    u.received, u.paid = r(_RECEIVED) and not u.schedule, r(_PAID)
    u.offtopic, u.later = r(_OFFTOPIC), r(_LATER)
    u.thanks, u.greeting = r(_THANKS), bool(_GREET.search(t))
    u.question = "amount" if r(_Q_AMOUNT) else "who" if r(_Q_WHO) else "where" if r(_Q_WHERE) else None
    u.address_ok = r(_ADDRESS_OK) and not is_addr
    u.address_talk = is_addr or r(_ADDRESS_TALK)
    if u.promise:
        u.want = False
    if u.offtopic and not (u.schedule and u.want):
        u.day = u.slot = u.day_problem = None       # "aaj match kaun jeeta" is not a delivery date
        u.want = False
    if u.question == "where" and not u.slot:
        u.want = True

    body = _DOUBLE_NO.sub(" ", _NO_PROBLEM.sub(" ", rest))
    negated_yes = bool(_YES_NEGATED.search(body))
    u.yes = bool(_YES.search(body)) and not negated_yes or bool(re.search(r"[👍👌✅🙏]", text)) and not _NO.search(body)
    u.no = negated_yes or bool(_NO.search(body))
    if u.yes and u.no:
        # "nahi nahi sahi hai" is a yes; "yes but not tomorrow" is handled through the schedule change.
        first_no, first_yes = _NO.search(body).start(), _YES.search(body).start()
        if u.schedule or u.day_rejected or u.cancel:
            u.no = False
        elif first_no < first_yes:
            u.no = False if re.search(r"(?:sahi|correct|right|theek|thik|सही|ठीक|சரி)", body, re.I) and not negated_yes else True
            u.yes = not u.no
        else:
            u.yes = False
    return u


# ---------------------------------------------------------------- the desk's money-promise guard
# A desk reply is checked harder than a customer message: people dodge a word list with hyphens, spaces,
# hidden characters, look-alike letters and misspellings. The customer NLU keeps using _PROMISE alone.
_HIDDEN = dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u2060\ufeff\u180e"), None)
_LOOKALIKE = str.maketrans("аеорсухіјѕкмтнвАЕОРСУХІЈЅКМТНВοαερνκτ", "aeopcyxijskmthbAEOPCYXIJSKMTHBoaepvkt")
_LEET = str.maketrans("0134@$5", "oieaass")
_MONEY_WORDS = ("refund", "refunds", "discount", "discounts", "cashback", "moneyback", "reimburse", "reimbursement", "compensation", "compensate")
_DESK_PROMISE = rx(
    r"reimburs\w*|(?:\d+|ten|five|twenty|fifty|\w+) percent (?:off|discount|kam|less)|(?:₹|rs\.?|inr) ?\d+ ?(?:off|kam|less|discount|back|wapas|vapas)|"
    r"\d+ ?(?:rs|rupees?|rupaye|rupaiye) ?(?:off|kam|less|discount|back|wapas|vapas)|(?:delivery|shipping|it) (?:is|will be|would be|will now be) (?:totally |completely )?free|"
    r"free of (?:cost|charge)|(?:no|zero) (?:delivery|shipping) (?:charge|fee)s?|(?:pay|give|send|return|transfer) (?:you |your )?(?:the )?(?:money|amount|paisa|paise|cash) back|"
    r"(?:money|paisa|paise|amount) (?:will be )?(?:returned|refunded|credited)|credit (?:to |in )?your (?:account|wallet)",
    r"मुफ्त|मुफत|फ्री|पैसे लौटा\S*|पैसा लौटा\S*|रकम लौटा\S*|रुपये लौटा\S*|पैसे वापिस|पैसा वापिस|कम कर देंगे|सस्ता",
    r"இலவசம்|பணம் திருப்பி|காசு திருப்பி")


def _near(word: str, target: str) -> bool:
    """True when word is target with at most one letter added, dropped or changed."""
    if abs(len(word) - len(target)) > 1:
        return False
    if len(word) == len(target):
        return sum(a != b for a, b in zip(word, target)) <= 1
    short, long_ = sorted((word, target), key=len)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))


def desk_promises_money(text: str) -> bool:
    """Does a desk reply promise a refund, discount, cashback or free delivery, however it is spelt?"""
    t = norm(unicodedata.normalize("NFKC", text).translate(_HIDDEN)).translate(_LOOKALIKE)
    if _PROMISE.search(t) or _DESK_PROMISE.search(t):
        return True
    low = t.lower()
    joined = re.sub(r"(?<=[a-z0-9])[-_.*·•'/]+(?=[a-z0-9])", "", low)            # re-fund, cash-back, money.back
    joined = re.sub(r"\b(?:[a-z0-9] +){2,}[a-z0-9]\b", lambda m: m.group().replace(" ", ""), joined)   # r e f u n d
    joined = re.sub(r"\b(cash|money) (back)\b", r"\1\2", joined)
    if _PROMISE.search(joined) or _DESK_PROMISE.search(joined):
        return True
    words = re.findall(r"[a-z0-9@$]+", joined)
    return any(_near(w.translate(_LEET), m) for w in words if len(w) >= 5 for m in _MONEY_WORDS)
