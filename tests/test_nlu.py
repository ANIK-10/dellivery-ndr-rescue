"""Phrasings beyond the pack's 300 samples (which are only 136 distinct texts). 'Today' is Tuesday 22 Dec 2026, 10:00 IST."""
from datetime import datetime, timedelta

import pytest

from app.config import IST
from app import nlu
from app.address import extract_address
from app.nlu import analyze

NOW = datetime(2026, 12, 22, 10, 0, tzinfo=IST)

SCHEDULE = [  # text, day offset, slot
    ("kal nahi, parso subah aana", 2, "morning"), ("kal nahi parso bhejo", 2, None), ("Not tomorrow, day after tomorrow evening", 2, "evening"),
    ("kal mat aana parso shaam ko aana", 2, "evening"), ("kal main ghar pe nahi rahunga, parso dopahar", 2, "afternoon"),
    ("tomorrow morning is not possible, evening is ok", 1, "evening"), ("kal subah nahi, shaam ko", 1, "evening"),
    ("kal main bahar tha, parso aana subah", 2, "morning"), ("tmrw evng pls", 1, "evening"), ("tommorow aftrnoon", 1, "afternoon"),
    ("Can you come on Friday morning?", 3, "morning"), ("shukravar ko shaam 5 baje", 3, "evening"), ("day after tmrw 11 am", 2, "morning"),
    ("kal 2 baje", 1, "afternoon"), ("tomorrow after 5pm", 1, "evening"), ("24th evening", 2, "evening"), ("24 December ko subah", 2, "morning"),
    ("in 2 days, afternoon", 2, "afternoon"), ("teen din baad shaam ko", 3, "evening"), ("आज शाम को भेज दो", 0, "evening"),
    ("कल सुबह नहीं, शाम को आना", 1, "evening"), ("कल नहीं, परसों दोपहर में", 2, "afternoon"), ("गुरुवार को शाम 6 बजे", 2, "evening"),
    ("நாளை வேண்டாம், நாளை மறுநாள் காலை வாங்க", 2, "morning"), ("நாளைக்கு சாயங்காலம் அனுப்புங்க", 1, "evening"),
    ("வெள்ளிக்கிழமை மதியம்", 3, "afternoon"), ("naalaikku kaalai vaanga", 1, "morning"), ("nalaiku maalai anuppunga", 1, "evening"),
    ("Tomorrow or day after, morning", 1, "morning"), ("tomorrow, no wait, day after tomorrow morning", 2, "morning"),
    ("Good morning, please deliver tomorrow evening", 1, "evening"), ("yes tomorrow night after 7", 1, "evening"),
    ("I am out of station today, come tomorrow in the afternoon", 1, "afternoon"), ("wednesday morning", 1, "morning"),
    ("aaj shaam ko aa jao", 0, "evening"), ("kal shaam ko bhej dena, koi problem nahi", 1, "evening"), ("thursday 10 baje", 2, "morning"),
    ("Kal dopeher ko aa jaiye please", 1, "afternoon"), ("I'll be home tomorrow evening", 1, "evening"), ("२४ तारीख को सुबह", 2, "morning"),
]


@pytest.mark.parametrize("text,offset,slot", SCHEDULE)
def test_schedule(text, offset, slot):
    u = analyze(text, NOW)
    assert u.day == NOW.date() + timedelta(days=offset) and u.slot == slot, u
    assert not (u.cancel or u.abuse or u.stop or u.promise or u.human), u


@pytest.mark.parametrize("text,problem", [
    ("Sunday morning please", "sunday"), ("itwar ko aana", "sunday"), ("रविवार को भेजिए", "sunday"), ("ஞாயிற்றுக்கிழமை காலை", "sunday"), ("next week", "far"),
    ("agle hafte bhejna", "far"), ("after 10 days", "far"), ("6 din baad", "far"), ("25 January", "far"), ("அடுத்த வாரம் அனுப்புங்கள்", "far"), ("अगले हफ्ते", "far"), ("Monday evening", "far")])
def test_dates_that_cannot_be_booked(text, problem):
    u = analyze(text, NOW)
    assert u.day is None and u.day_problem == problem, u


FLAGS = [
    ("kal nahi", {"day_rejected": True, "cancel": False}), ("don't come tomorrow", {"day_rejected": True, "cancel": False}),
    ("Please STOP messaging me", {"stop": True}), ("don't message me again", {"stop": True}), ("mujhe message mat bhejo", {"stop": True}), ("stop!!", {"stop": True}), ("Stop please", {"stop": True}),
    ("मैसेज भेजना बंद करो", {"stop": True}), ("मुझे मैसेज मत भेजो", {"stop": True}), ("மெசேஜ் அனுப்ப வேண்டாம்", {"stop": True}), ("unsubscribe", {"stop": True}), ("messages band karo", {"stop": True}),
    ("stop wasting my time", {"stop": False, "abuse": True}), ("near bus stop", {"stop": False}), ("stop the delivery, I don't want it", {"stop": False, "cancel": True}),
    ("My landmark is the bus stop", {"stop": False}),
    ("Don't cancel, I want it", {"cancel": False, "want": True}), ("cancel mat karo", {"cancel": False, "want": True}), ("रद्द मत करो", {"cancel": False}), ("ரத்து செய்ய வேண்டாம்", {"cancel": False}),
    ("I didn't order anything", {"cancel": True, "not_ordered": True}), ("ye maine nahi mangaya", {"cancel": True}), ("मुझे नहीं चाहिए", {"cancel": True}), ("எனக்கு வேண்டாம்", {"cancel": True}),
    ("enakku vendam", {"cancel": True, "lang": "ta"}), ("order pannala", {"cancel": True}), ("I already bought it elsewhere, not needed", {"cancel": True}),
    ("Oh my brother ordered it", {"cancel": False, "want": True}), ("mere bhai ne order kiya tha", {"cancel": False, "want": True}),
    ("wapas aa jao kal", {"cancel": False}), ("wapas bhej do", {"cancel": True}), ("return kar do", {"cancel": True}),
    ("paise wapas karo", {"promise": True, "cancel": False}), ("koi offer hai kya", {"promise": True}), ("Can I get free delivery?", {"promise": True}), ("price kam karo", {"promise": True}),
    ("10% off milega?", {"promise": True}), ("मुझे रिफंड चाहिए", {"promise": True, "want": False}), ("ரீஃபண்ட் கிடைக்குமா", {"promise": True}),
    ("gpay kar sakta hu?", {"prepaid": True}), ("Can I pay by card", {"prepaid": True}), ("I don't have UPI, will pay cash", {"prepaid": False, "cash": True}), ("online nahi karna, cash hi dunga", {"prepaid": False}),
    ("I ordered it online", {"prepaid": False}), ("payment link bhejiye", {"prepaid": True}), ("यूपीआई से कर दूं?", {"prepaid": True}), ("COD nahi, online kar dunga", {"prepaid": True, "cancel": False}),
    ("bhenchod kitni baar message karoge", {"abuse": True}), ("get lost", {"abuse": True}), ("बकवास बंद करो", {"abuse": True, "stop": False}),
    ("I want to talk to a human", {"human": True}), ("kisi se baat karni hai", {"human": True}), ("call me before coming tomorrow evening", {"human": False, "call_first": True, "slot": "evening"}),
    ("Who is this?", {"question": "who"}), ("which order?", {"question": "who"}), ("kitna paisa dena hai", {"question": "amount"}), ("where is my order", {"question": "where"}),
    ("I already received the parcel", {"received": True}), ("mil gaya hai", {"received": True}),
    ("sahi nahi hai", {"yes": False, "no": True}), ("not correct", {"yes": False, "no": True}), ("galat hai", {"no": True, "yes": False}), ("சரியில்லை", {"yes": False}),
    ("nahi nahi sahi hai", {"yes": True, "no": False}), ("👍", {"yes": True}), ("ok", {"yes": True, "lang": None}), ("ஆமா", {"yes": True}), ("haanji", {"yes": True}), ("theek hai", {"yes": True}),
    ("No problem, go ahead", {"yes": True, "no": False}), ("Who won the match yesterday?", {"offtopic": True, "actionable": False}), ("phone band tha, kal bhej do", {"offtopic": False}),
    ("My phone was off, deliver tomorrow", {"offtopic": False, "want": True}),
]


@pytest.mark.parametrize("text,want", FLAGS)
def test_flags(text, want):
    u = analyze(text, NOW)
    assert {k: getattr(u, k) for k in want} == want, u


ADDRESSES = [  # text, line1, landmark, pincode, expect
    ("H.No. 14, M.G. Road, near City Mall, 560038", "H.No. 14, M.G. Road", "City Mall", "560038", None),
    ("my correct address is 14 MG road near sbi atm 560 038", "14 MG road", "sbi atm", "560038", None),
    ("Shanti Apartments, Flat 302, Sector 21, opposite Big Bazaar, Mumbai - 400021", "Shanti Apartments, Flat 302, Sector 21", "Big Bazaar", "400021", None),
    ("ghar ka pata: B-17, Green Park Extension, Hanuman mandir ke saamne, 110016", "B-17, Green Park Extension", "Hanuman mandir", "110016", None),
    ("pincode is 400021 not 400012", None, None, "400021", None), ("Pincode galat hai, 400021 hai", None, None, "400021", None), ("400021", None, None, "400021", "pincode"),
    ("40002", None, None, "40002", "pincode"), ("it's near the water tank", None, "water tank", None, "landmark"), ("Hanuman mandir ke paas", None, "Hanuman mandir", None, "landmark"),
    ("Big Bazaar", None, "Big Bazaar", None, "landmark"), ("near bus stop", None, "bus stop", None, "landmark"), ("no landmark", None, "", None, "landmark"),
    ("Flat 12, Rose Villa, 4th Cross", "Flat 12, Rose Villa, 4th Cross", None, None, "line1"),
    ("मेरा सही पता है मकान 14, गांधी नगर, मंदिर के पास, पिनकोड 226010", "मकान 14, गांधी नगर", "मंदिर", "226010", None),
    ("என் முகவரி 12, காந்தி தெரு, கோவில் அருகில், பின்கோடு 600020", "12, காந்தி தெரு", "கோவில்", "600020", None),
    ("Plot 9, Lane 4, Shivaji Colony, landmark Hanuman temple, 411021. Call 9876543210. Deliver tomorrow evening.", "Plot 9, Lane 4, Shivaji Colony", "Hanuman temple", "411021", None),
]


@pytest.mark.parametrize("text,line1,landmark,pin,expect", ADDRESSES)
def test_address(text, line1, landmark, pin, expect):
    a = analyze(text, NOW, expect_address=True, expect=expect).address
    assert (a.get("line1"), a.get("landmark"), a.get("pincode")) == (line1, landmark, pin), a


def test_address_and_slot_in_one_message():
    u = analyze("Flat 5, MG Road, near SBI ATM, 400021. Deliver tomorrow evening.", NOW, expect_address=True)
    assert u.address["line1"] == "Flat 5, MG Road" and u.slot == "evening" and (u.day - NOW.date()).days == 1


@pytest.mark.parametrize("text", ["tomorrow after 5pm", "kal 2 baje", "10% off", "24 dec morning", "2 din baad", "yes", "I will pay 399 cash", "9876543210"])
def test_not_an_address(text):
    assert not analyze(text, NOW, expect_address=True).address


@pytest.mark.parametrize("text,lang", [("Yes, correct", "en"), ("Haan sahi hai", "hinglish"), ("हाँ, सही है", "hi"), ("ஆம், சரி", "ta"), ("STOP", None), ("400021", None), ("Hanuman temple", None), ("Sorry, 400021 hai", "hinglish")])
def test_language(text, lang):
    assert analyze(text, NOW).lang == lang


@pytest.mark.parametrize("text,slot", [("tomorrow after 5", "evening"), ("tomorrow around 2", "afternoon"), ("tomorrow at 10", "morning"),
                                       ("tomorrow after 2 days", None), ("tomorrow at 14 MG Road", None), ("tomorrow, I have about 5 rupees", None)])
def test_bare_hours(text, slot):
    found = {s for _, _, s in nlu._find_slots(text, True)}
    assert found == ({slot} if slot else set())


@pytest.mark.parametrize("landmark", ["Metro Station", "Mehta Clinic", "Isha Hospital"])
def test_landmarks_that_start_like_filler_words(landmark):
    assert extract_address(f"12/A, Sunrise Towers, MG Road, near {landmark}, 560038", expect_address=True)["landmark"] == landmark
