"""Every sentence the agent can say, in four languages.

The agent never sends free-form model text. That is how "never promise a refund or discount" is guaranteed:
there is no path from a model, or from a customer's message, to a promise.
"""
from datetime import date

LANGS = ("en", "hi", "hinglish", "ta")

T: dict[str, dict[str, str]] = {
    "hello": {
        "en": "Hi {name}, this is Dellivery about your {brand} order ({item}, ₹{amount} cash on delivery).",
        "hi": "नमस्ते {name}, मैं Dellivery से हूँ। यह आपके {brand} ऑर्डर ({item}, ₹{amount} कैश ऑन डिलीवरी) के बारे में है।",
        "hinglish": "Namaste {name}, main Dellivery se hoon. Yeh aapke {brand} order ({item}, ₹{amount} cash on delivery) ke baare mein hai.",
        "ta": "வணக்கம் {name}, நான் Dellivery-யிலிருந்து பேசுகிறேன். இது உங்கள் {brand} ஆர்டர் ({item}, ₹{amount} கேஷ் ஆன் டெலிவரி) பற்றியது."},
    "hello_friendly": {
        "en": "Hey {name}! Dellivery here, about your {brand} order ({item}, ₹{amount} cash on delivery).",
        "hi": "नमस्ते {name}! Dellivery से, आपके {brand} ऑर्डर ({item}, ₹{amount} कैश ऑन डिलीवरी) के बारे में।",
        "hinglish": "Hi {name}! Dellivery se, aapke {brand} order ({item}, ₹{amount} cash on delivery) ke baare mein.",
        "ta": "வணக்கம் {name}! Dellivery-யிலிருந்து, உங்கள் {brand} ஆர்டர் ({item}, ₹{amount} கேஷ் ஆன் டெலிவரி) பற்றி."},
    "why_CUSTOMER_NOT_REACHABLE": {
        "en": "Our courier came to deliver it but could not reach you.", "hi": "हमारा कूरियर डिलीवरी के लिए आया था, पर आपसे संपर्क नहीं हो पाया।",
        "hinglish": "Hamara courier delivery ke liye aaya tha, par aapse contact nahi ho paya.", "ta": "எங்கள் கூரியர் டெலிவரிக்கு வந்தார், ஆனால் உங்களைத் தொடர்பு கொள்ள முடியவில்லை."},
    "why_FUTURE_DELIVERY_REQUESTED": {
        "en": "You asked our courier to come at a later time.", "hi": "आपने कूरियर से बाद में आने को कहा था।",
        "hinglish": "Aapne courier ko baad mein aane ko kaha tha.", "ta": "பிறகு வருமாறு எங்கள் கூரியரிடம் கேட்டிருந்தீர்கள்."},
    "why_ADDRESS_ISSUE": {
        "en": "Our courier could not find the address.", "hi": "हमारे कूरियर को पता नहीं मिल पाया।",
        "hinglish": "Hamare courier ko address nahi mil paya.", "ta": "எங்கள் கூரியரால் முகவரியைக் கண்டுபிடிக்க முடியவில்லை."},
    "why_COD_NOT_READY": {
        "en": "The delivery did not happen because cash was not ready.", "hi": "नकद तैयार न होने से डिलीवरी नहीं हो पाई।",
        "hinglish": "Cash ready nahi hone se delivery nahi ho payi.", "ta": "பணம் தயாராக இல்லாததால் டெலிவரி நடக்கவில்லை."},
    "why_CUSTOMER_REFUSED": {
        "en": "Our courier reported that the parcel was not accepted.", "hi": "कूरियर के अनुसार पार्सल स्वीकार नहीं किया गया।",
        "hinglish": "Courier ke hisaab se parcel accept nahi hua.", "ta": "பார்சல் ஏற்கப்படவில்லை என்று எங்கள் கூரியர் தெரிவித்தார்."},
    "ask_slot": {
        "en": "Which day and time suits you for delivery? You can choose {days}: morning (9 am–12 pm), afternoon (12–4 pm) or evening (4–8 pm).",
        "hi": "डिलीवरी के लिए कौन सा दिन और समय ठीक रहेगा? आप चुन सकते हैं {days}: सुबह (9–12 बजे), दोपहर (12–4 बजे) या शाम (4–8 बजे)।",
        "hinglish": "Delivery ke liye kaunsa din aur time theek rahega? Aap choose kar sakte hain {days}: subah (9–12 baje), dopahar (12–4 baje) ya shaam (4–8 baje).",
        "ta": "டெலிவரிக்கு எந்த நாள், எந்த நேரம் வசதி? நீங்கள் தேர்வு செய்யலாம் {days}: காலை (9–12 மணி), மதியம் (12–4 மணி) அல்லது மாலை (4–8 மணி)."},
    "outside_hours": {
        "en": "Our couriers deliver between 9 am and 8 pm, so I have taken the nearest slot.", "hi": "हमारे कूरियर सुबह 9 से रात 8 बजे तक डिलीवरी करते हैं, इसलिए मैंने सबसे पास का समय लिया है।",
        "hinglish": "Hamare courier subah 9 se raat 8 baje tak delivery karte hain, isliye maine sabse paas ka time liya hai.", "ta": "எங்கள் கூரியர்கள் காலை 9 முதல் இரவு 8 மணி வரை டெலிவரி செய்வார்கள், எனவே அருகிலுள்ள நேரத்தை எடுத்துள்ளேன்."},
    "ask_time": {
        "en": "{day}: which time suits you, {slots}?", "hi": "{day}: कौन सा समय ठीक रहेगा, {slots}?",
        "hinglish": "{day}: kaunsa time theek rahega, {slots}?", "ta": "{day}: எந்த நேரம் வசதி, {slots}?"},
    "ask_day": {
        "en": "Which day would you like the {slot} delivery: {days}?", "hi": "{slot} की डिलीवरी किस दिन चाहिए: {days}?",
        "hinglish": "{slot} ki delivery kis din chahiye: {days}?", "ta": "{slot} டெலிவரி எந்த நாள் வேண்டும்: {days}?"},
    "ask_refused": {
        "en": "Would you still like to receive this order, or should we return it to the seller?", "hi": "क्या आप यह ऑर्डर लेना चाहेंगे, या हम इसे विक्रेता को लौटा दें?",
        "hinglish": "Kya aap yeh order lena chahenge, ya hum ise seller ko return kar dein?", "ta": "இந்த ஆர்டர் உங்களுக்கு வேண்டுமா, அல்லது விற்பனையாளருக்குத் திருப்பி அனுப்பட்டுமா?"},
    "ask_cod": {
        "en": "Would you like to pay online instead? We can send you a payment link. Or keep cash ready and tell us a day and time: {days}.",
        "hi": "क्या आप ऑनलाइन भुगतान करना चाहेंगे? हम पेमेंट लिंक भेज सकते हैं। या नकद तैयार रखें और दिन व समय बताएं: {days}।",
        "hinglish": "Kya aap online payment karna chahenge? Hum payment link bhej sakte hain. Ya cash ready rakhein aur din aur time batayein: {days}.",
        "ta": "ஆன்லைனில் பணம் செலுத்த விரும்புகிறீர்களா? கட்டண லிங்க் அனுப்பலாம். அல்லது பணத்தைத் தயாராக வைத்து நாள், நேரம் சொல்லுங்கள்: {days}."},
    "ask_address": {
        "en": "Please send the full address with house number, a nearby landmark and the 6-digit pincode.",
        "hi": "कृपया पूरा पता भेजें: मकान नंबर, पास का कोई लैंडमार्क और 6 अंकों का पिनकोड।",
        "hinglish": "Please poora address bhejein: house number, paas ka landmark aur 6 digit ka pincode.",
        "ta": "முழு முகவரியை அனுப்புங்கள்: வீட்டு எண், அருகிலுள்ள அடையாளம் மற்றும் 6 இலக்க பின்கோடு."},
    "ask_address_or_ok": {
        "en": "Noted. But our courier could not find the address last time. Please send the house number, a landmark and the pincode, or reply \"address is correct\".",
        "hi": "ठीक है। लेकिन पिछली बार कूरियर को पता नहीं मिला। कृपया मकान नंबर, लैंडमार्क और पिनकोड भेजें, या लिखें \"पता सही है\"।",
        "hinglish": "Theek hai. Lekin pichli baar courier ko address nahi mila. Please house number, landmark aur pincode bhejein, ya likhein \"address sahi hai\".",
        "ta": "சரி. ஆனால் கடந்த முறை கூரியரால் முகவரியைக் கண்டுபிடிக்க முடியவில்லை. வீட்டு எண், அடையாளம், பின்கோடு அனுப்புங்கள், அல்லது \"முகவரி சரி\" என்று பதிலளியுங்கள்."},
    "ask_line1": {
        "en": "Please send your house or flat number with the street or area.", "hi": "कृपया मकान या फ्लैट नंबर और गली/इलाका भेजें।",
        "hinglish": "Please apna house ya flat number aur gali/area bhejein.", "ta": "வீடு அல்லது பிளாட் எண்ணுடன் தெரு/பகுதியை அனுப்புங்கள்."},
    "ask_landmark": {
        "en": "Is there a landmark nearby (shop, temple, school) to help the courier? If not, reply \"no landmark\".",
        "hi": "पास में कोई लैंडमार्क (दुकान, मंदिर, स्कूल) है? अगर नहीं, तो लिखें \"कोई लैंडमार्क नहीं\"।",
        "hinglish": "Paas mein koi landmark (dukaan, mandir, school) hai? Agar nahi, toh likhein \"no landmark\".",
        "ta": "அருகில் அடையாளம் (கடை, கோவில், பள்ளி) ஏதாவது உள்ளதா? இல்லையென்றால் \"இல்லை\" என்று பதிலளியுங்கள்."},
    "ask_pincode": {
        "en": "What is the 6-digit pincode?", "hi": "6 अंकों का पिनकोड क्या है?", "hinglish": "6 digit ka pincode kya hai?", "ta": "6 இலக்க பின்கோடு என்ன?"},
    "bad_pincode": {
        "en": "{pin} does not look right, a pincode has 6 digits. Please send the correct pincode.", "hi": "{pin} सही नहीं लग रहा, पिनकोड 6 अंकों का होता है। कृपया सही पिनकोड भेजें।",
        "hinglish": "{pin} sahi nahi lag raha, pincode 6 digit ka hota hai. Please sahi pincode bhejein.", "ta": "{pin} சரியாக இல்லை, பின்கோடு 6 இலக்கங்கள் கொண்டது. சரியான பின்கோடை அனுப்புங்கள்."},
    "unserviceable": {
        "en": "Sorry, we do not deliver to pincode {pin}. Please check the pincode, or send another address where we can deliver.",
        "hi": "माफ़ कीजिए, हम पिनकोड {pin} पर डिलीवरी नहीं करते। कृपया पिनकोड जाँचें, या कोई दूसरा पता भेजें।",
        "hinglish": "Sorry, hum pincode {pin} par delivery nahi karte. Please pincode check karein, ya koi doosra address bhejein.",
        "ta": "மன்னிக்கவும், {pin} பின்கோடுக்கு நாங்கள் டெலிவரி செய்வதில்லை. பின்கோடைச் சரிபாருங்கள், அல்லது வேறு முகவரியை அனுப்புங்கள்."},
    "confirm": {
        "en": "Please confirm: {summary}. Is this correct? Reply YES to confirm.", "hi": "कृपया पुष्टि करें: {summary}। क्या यह सही है? पुष्टि के लिए \"हाँ\" लिखें।",
        "hinglish": "Please confirm karein: {summary}. Kya yeh sahi hai? Confirm karne ke liye \"haan\" likhein.", "ta": "உறுதிப்படுத்துங்கள்: {summary}. இது சரியா? உறுதிப்படுத்த \"ஆம்\" என்று பதிலளியுங்கள்."},
    "confirm_rto": {
        "en": "Understood. Shall we cancel this delivery and return the parcel to {brand}? Reply YES to confirm.", "hi": "ठीक है। क्या हम यह डिलीवरी रद्द करके पार्सल {brand} को लौटा दें? पुष्टि के लिए \"हाँ\" लिखें।",
        "hinglish": "Theek hai. Kya hum yeh delivery cancel karke parcel {brand} ko return kar dein? Confirm karne ke liye \"haan\" likhein.",
        "ta": "சரி. இந்த டெலிவரியை ரத்து செய்து பார்சலை {brand}-க்குத் திருப்பி அனுப்பட்டுமா? உறுதிப்படுத்த \"ஆம்\" என்று பதிலளியுங்கள்."},
    "maybe_family": {
        "en": "Sorry about that. Sometimes a family member places the order.", "hi": "असुविधा के लिए खेद है। कभी-कभी घर का कोई सदस्य ऑर्डर कर देता है।",
        "hinglish": "Sorry. Kabhi kabhi ghar ka koi member order kar deta hai.", "ta": "மன்னிக்கவும். சில நேரங்களில் குடும்பத்தினர் ஆர்டர் செய்திருக்கலாம்."},
    "sum_reattempt": {"en": "delivery {day}, {slot}", "hi": "डिलीवरी {day}, {slot}", "hinglish": "delivery {day}, {slot}", "ta": "டெலிவரி {day}, {slot}"},
    "sum_address": {"en": "new address: {address}", "hi": "नया पता: {address}", "hinglish": "naya address: {address}", "ta": "புதிய முகவரி: {address}"},
    "sum_prepaid": {"en": "pay ₹{amount} online with a payment link instead of cash", "hi": "नकद की जगह ₹{amount} का ऑनलाइन भुगतान, पेमेंट लिंक से", "hinglish": "cash ki jagah ₹{amount} online payment, payment link se", "ta": "பணத்திற்குப் பதிலாக ₹{amount} ஆன்லைனில் கட்டண லிங்க் மூலம் செலுத்துதல்"},
    "sunday": {"en": "We do not deliver on Sundays.", "hi": "रविवार को डिलीवरी नहीं होती।", "hinglish": "Sunday ko delivery nahi hoti.", "ta": "ஞாயிற்றுக்கிழமைகளில் டெலிவரி இல்லை."},
    "far": {"en": "We can only book a delivery up to 3 days ahead.", "hi": "हम ज़्यादा से ज़्यादा 3 दिन आगे तक की डिलीवरी बुक कर सकते हैं।", "hinglish": "Hum zyada se zyada 3 din aage tak ki delivery book kar sakte hain.", "ta": "அதிகபட்சம் 3 நாட்கள் வரை மட்டுமே டெலிவரியைப் பதிவு செய்ய முடியும்."},
    "past": {"en": "That time has already passed.", "hi": "वह समय निकल चुका है।", "hinglish": "Woh time nikal chuka hai.", "ta": "அந்த நேரம் கடந்துவிட்டது."},
    "done_reattempt": {
        "en": "Done. Your delivery is booked for {day}, {slot}.", "hi": "हो गया। आपकी डिलीवरी {day}, {slot} के लिए बुक है।",
        "hinglish": "Ho gaya. Aapki delivery {day}, {slot} ke liye book hai.", "ta": "முடிந்தது. உங்கள் டெலிவரி {day}, {slot} பதிவு செய்யப்பட்டுள்ளது."},
    "done_address": {"en": "Your address is updated.", "hi": "आपका पता अपडेट हो गया है।", "hinglish": "Aapka address update ho gaya hai.", "ta": "உங்கள் முகவரி புதுப்பிக்கப்பட்டது."},
    "done_prepaid": {
        "en": "Your payment link is ready: {link}", "hi": "आपका पेमेंट लिंक तैयार है: {link}", "hinglish": "Aapka payment link ready hai: {link}", "ta": "உங்கள் கட்டண லிங்க் தயார்: {link}"},
    "done_rto": {
        "en": "Done. The delivery is cancelled and the parcel will go back to {brand}. No action is needed from you.", "hi": "हो गया। डिलीवरी रद्द कर दी गई है और पार्सल {brand} को लौट जाएगा। आपको कुछ नहीं करना है।",
        "hinglish": "Ho gaya. Delivery cancel kar di gayi hai aur parcel {brand} ko wapas jayega. Aapko kuch nahi karna hai.", "ta": "முடிந்தது. டெலிவரி ரத்து செய்யப்பட்டது, பார்சல் {brand}-க்குத் திரும்பும். நீங்கள் எதுவும் செய்ய வேண்டியதில்லை."},
    "still_booked": {"en": "It will come {day}, {slot}, as booked.", "hi": "यह {day}, {slot} को आएगा, जैसा बुक है।", "hinglish": "Yeh {day}, {slot} ko aayega, jaisa book hai.", "ta": "பதிவு செய்தபடி {day}, {slot} வரும்."},
    "opt_out": {
        "en": "You are opted out. We will not message you again. Send START if you want our messages back.", "hi": "आपको सूची से हटा दिया गया है। अब हम आपको मैसेज नहीं करेंगे। मैसेज फिर से चाहिए तो START भेजें।",
        "hinglish": "Aapko list se hata diya gaya hai. Ab hum aapko message nahi karenge. Messages phir se chahiye toh START bhejein.", "ta": "உங்கள் விருப்பப்படி விலக்கப்பட்டுள்ளீர்கள். இனி உங்களுக்கு செய்தி அனுப்ப மாட்டோம். மீண்டும் செய்திகள் வேண்டுமெனில் START அனுப்புங்கள்."},
    "opt_in": {
        "en": "Welcome back. You will get our messages again. Our support team will reply here to help with your delivery.", "hi": "आपका फिर से स्वागत है। अब आपको हमारे मैसेज फिर से मिलेंगे। हमारी सपोर्ट टीम आपकी डिलीवरी में मदद के लिए यहीं जवाब देगी।",
        "hinglish": "Welcome back. Ab aapko hamare messages phir se milenge. Hamari support team aapki delivery mein madad ke liye yahin reply karegi.", "ta": "மீண்டும் வருக. இனி எங்கள் செய்திகள் உங்களுக்கு மீண்டும் வரும். உங்கள் டெலிவரிக்கு உதவ எங்கள் ஆதரவுக் குழு இங்கே பதிலளிக்கும்."},
    "apology": {
        "en": "I am sorry about the missed delivery and the trouble it has caused you. Let me sort it out now.", "hi": "डिलीवरी न हो पाने और इससे हुई परेशानी के लिए मुझे खेद है। चलिए, इसे अभी ठीक करते हैं।",
        "hinglish": "Delivery na ho paane aur isse hui pareshani ke liye sorry. Chaliye, ise abhi theek karte hain.", "ta": "டெலிவரி தவறியதற்கும் அதனால் ஏற்பட்ட சிரமத்திற்கும் வருந்துகிறேன். இப்போதே சரிசெய்வோம்."},
    "polite_close": {
        "en": "Sorry for the trouble. We will not take more of your time. If you need help with this order, reply HELP and our support team will take over.",
        "hi": "असुविधा के लिए क्षमा करें। हम आपका और समय नहीं लेंगे। इस ऑर्डर में मदद चाहिए तो \"मदद\" लिखें, हमारी सपोर्ट टीम बात करेगी।",
        "hinglish": "Takleef ke liye sorry. Hum aapka aur time nahi lenge. Is order mein madad chahiye toh HELP likhein, hamari support team baat karegi.",
        "ta": "சிரமத்திற்கு மன்னிக்கவும். உங்கள் நேரத்தை மேலும் எடுக்க மாட்டோம். இந்த ஆர்டர் தொடர்பாக உதவி தேவைப்பட்டால் \"உதவி\" என்று அனுப்புங்கள், எங்கள் ஆதரவுக் குழு பேசும்."},
    "no_promise": {
        "en": "Sorry, I cannot offer or promise any discount, refund or change in charges. I can arrange a new delivery, or return the parcel to the seller. Which would you prefer?",
        "hi": "माफ़ कीजिए, मैं कोई छूट, रिफंड या शुल्क में बदलाव का वादा नहीं कर सकता। मैं नई डिलीवरी तय कर सकता हूँ, या पार्सल विक्रेता को लौटा सकता हूँ। आप क्या चाहेंगे?",
        "hinglish": "Sorry, main koi discount, refund ya charges mein badlav ka vaada nahi kar sakta. Main nayi delivery arrange kar sakta hoon, ya parcel seller ko return kar sakta hoon. Aap kya chahenge?",
        "ta": "மன்னிக்கவும், தள்ளுபடி, ரீஃபண்ட் அல்லது கட்டண மாற்றம் எதையும் என்னால் உறுதியளிக்க முடியாது. மீண்டும் டெலிவரி ஏற்பாடு செய்யலாம், அல்லது பார்சலை விற்பனையாளருக்குத் திருப்பி அனுப்பலாம். எது வேண்டும்?"},
    "no_promise_short": {
        "en": "Sorry, I cannot offer or promise any discount or refund.", "hi": "माफ़ कीजिए, मैं किसी छूट या रिफंड का वादा नहीं कर सकता।",
        "hinglish": "Sorry, main kisi discount ya refund ka vaada nahi kar sakta.", "ta": "மன்னிக்கவும், தள்ளுபடி அல்லது ரீஃபண்ட் எதையும் என்னால் உறுதியளிக்க முடியாது."},
    "redirect": {
        "en": "I can only help with your {brand} delivery.", "hi": "मैं केवल आपकी {brand} डिलीवरी में मदद कर सकता हूँ।", "hinglish": "Main sirf aapki {brand} delivery mein madad kar sakta hoon.", "ta": "உங்கள் {brand} டெலிவரிக்கு மட்டுமே என்னால் உதவ முடியும்."},
    "unclear": {"en": "Sorry, I did not understand that.", "hi": "माफ़ कीजिए, मैं समझ नहीं पाया।", "hinglish": "Sorry, main samajh nahi paya.", "ta": "மன்னிக்கவும், எனக்குப் புரியவில்லை."},
    "handoff": {
        "en": "I am passing this to our support team. They will reply to you here.", "hi": "मैं यह हमारी सपोर्ट टीम को दे रहा हूँ। वे आपको यहीं जवाब देंगे।",
        "hinglish": "Main yeh hamari support team ko de raha hoon. Woh aapko yahin reply karenge.", "ta": "இதை எங்கள் ஆதரவுக் குழுவிடம் ஒப்படைக்கிறேன். அவர்கள் உங்களுக்கு இங்கேயே பதிலளிப்பார்கள்."},
    "delayed": {
        "en": "I have noted your request, but our system is slow right now, so it is not confirmed yet. I will message you here once it is.", "hi": "मैंने आपका अनुरोध नोट कर लिया है, पर सिस्टम अभी धीमा है, इसलिए यह अभी पक्का नहीं है। पक्का होते ही यहीं मैसेज करूँगा।",
        "hinglish": "Maine aapki request note kar li hai, par system abhi slow hai, isliye yeh abhi confirm nahi hai. Confirm hote hi yahin message karunga.", "ta": "உங்கள் கோரிக்கையைக் குறித்துக்கொண்டேன், ஆனால் சிஸ்டம் இப்போது மெதுவாக உள்ளது, எனவே இன்னும் உறுதியாகவில்லை. உறுதியானதும் இங்கே தெரிவிக்கிறேன்."},
    "ask_change": {"en": "No problem. What should I change?", "hi": "कोई बात नहीं। क्या बदलना है?", "hinglish": "Koi baat nahi. Kya change karna hai?", "ta": "பரவாயில்லை. எதை மாற்ற வேண்டும்?"},
    "later": {"en": "Sure. Reply here when you are ready.", "hi": "ठीक है। जब समय मिले, यहीं जवाब दें।", "hinglish": "Theek hai. Jab time mile, yahin reply karein.", "ta": "சரி. உங்களுக்கு வசதியானபோது இங்கே பதிலளியுங்கள்."},
    "welcome": {"en": "Thank you!", "hi": "धन्यवाद!", "hinglish": "Dhanyavaad!", "ta": "நன்றி!"},
    "about": {
        "en": "This is Dellivery, the courier for {brand}. Your order is {item}, tracking number {awb}, ₹{amount} cash on delivery.", "hi": "यह Dellivery है, {brand} की कूरियर सेवा। आपका ऑर्डर {item} है, ट्रैकिंग नंबर {awb}, ₹{amount} कैश ऑन डिलीवरी।",
        "hinglish": "Yeh Dellivery hai, {brand} ki courier service. Aapka order {item} hai, tracking number {awb}, ₹{amount} cash on delivery.", "ta": "இது Dellivery, {brand}-இன் கூரியர் சேவை. உங்கள் ஆர்டர் {item}, டிராக்கிங் எண் {awb}, ₹{amount} கேஷ் ஆன் டெலிவரி."},
    "amount": {"en": "The amount to pay is ₹{amount}.", "hi": "भुगतान की राशि ₹{amount} है।", "hinglish": "Payment amount ₹{amount} hai.", "ta": "செலுத்த வேண்டிய தொகை ₹{amount}."},
    "reminder": {
        "en": "Reminder: your {brand} order is still waiting.", "hi": "याद दिला दें: आपका {brand} ऑर्डर अभी रुका हुआ है।", "hinglish": "Reminder: aapka {brand} order abhi ruka hua hai.", "ta": "நினைவூட்டல்: உங்கள் {brand} ஆர்டர் இன்னும் காத்திருக்கிறது."},
    "stop_hint": {"en": "Reply STOP to stop these messages.", "hi": "मैसेज बंद करने के लिए STOP लिखें।", "hinglish": "Messages band karne ke liye STOP likhein.", "ta": "செய்திகளை நிறுத்த STOP என்று அனுப்புங்கள்."},
    "phone_noted": {"en": "Thank you, I have noted your number. The courier will call you before coming.", "hi": "धन्यवाद, मैंने आपका नंबर नोट कर लिया है। कूरियर आने से पहले आपको कॉल करेगा।",
                    "hinglish": "Thank you, maine aapka number note kar liya hai. Courier aane se pehle aapko call karega.", "ta": "நன்றி, உங்கள் எண்ணைக் குறித்துக்கொண்டேன். கூரியர் வருவதற்கு முன் உங்களை அழைப்பார்."},
    "ops_waiting": {"en": "Our support team has your message and will reply here soon.", "hi": "हमारी सपोर्ट टीम को आपका मैसेज मिल गया है। वे जल्द ही यहीं जवाब देंगे।",
                    "hinglish": "Hamari support team ko aapka message mil gaya hai. Woh jaldi yahin reply karenge.", "ta": "உங்கள் செய்தி எங்கள் ஆதரவுக் குழுவிடம் உள்ளது. விரைவில் இங்கே பதிலளிப்பார்கள்."},
    "call_noted": {"en": "I will ask the courier to call before coming.", "hi": "मैं कूरियर से आने से पहले कॉल करने को कहूँगा।", "hinglish": "Main courier se aane se pehle call karne ko kahunga.", "ta": "வருவதற்கு முன் அழைக்குமாறு கூரியரிடம் சொல்கிறேன்."},
}

# Slot names carry their clock times everywhere the customer reads them.
SLOT_NAMES = {"en": {"morning": "morning (9 am–12 pm)", "afternoon": "afternoon (12–4 pm)", "evening": "evening (4–8 pm)"},
              "hi": {"morning": "सुबह (9–12 बजे)", "afternoon": "दोपहर (12–4 बजे)", "evening": "शाम (4–8 बजे)"},
              "hinglish": {"morning": "subah (9–12 baje)", "afternoon": "dopahar (12–4 baje)", "evening": "shaam (4–8 baje)"},
              "ta": {"morning": "காலை (9–12 மணி)", "afternoon": "மதியம் (12–4 மணி)", "evening": "மாலை (4–8 மணி)"}}
_REL = {"en": ["today", "tomorrow", "day after tomorrow"], "hi": ["आज", "कल", "परसों"], "hinglish": ["aaj", "kal", "parso"], "ta": ["இன்று", "நாளை", "நாளை மறுநாள்"]}
_WD = {"en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"], "hi": ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"],
       "hinglish": ["Somvar", "Mangalvar", "Budhvar", "Guruvar", "Shukravar", "Shanivar", "Ravivar"], "ta": ["திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு"]}
_MON = {"en": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), "hi": "जनवरी फ़रवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर नवंबर दिसंबर".split(),
        "ta": "ஜனவரி பிப்ரவரி மார்ச் ஏப்ரல் மே ஜூன் ஜூலை ஆகஸ்ட் செப்டம்பர் அக்டோபர் நவம்பர் டிசம்பர்".split()}
_MON["hinglish"] = _MON["en"]
_OR = {"en": " or ", "hi": " या ", "hinglish": " ya ", "ta": " அல்லது "}


def say(key: str, lang: str, **kw) -> str:
    return T[key][lang].format(**kw)


def day_name(d: date, today: date, lang: str) -> str:
    """Always carries the calendar date: "kal" means both tomorrow and yesterday."""
    n = (d - today).days
    label = f"{_WD[lang][d.weekday()]} {d.day} {_MON[lang][d.month - 1]}"
    return f"{_REL[lang][n]} ({label})" if 0 <= n < 3 else label


def join_or(items: list[str], lang: str) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + _OR[lang] + items[-1]
