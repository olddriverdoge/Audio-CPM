# -*- coding: utf-8 -*-
"""MusicNN 双词表（MTT + MSD）标签与音乐语义概念映射。

模型来源：MusicNN（MTT_musicnn / MSD_musicnn, 790k 参数，音乐专用 mel-spectrogram CNN）。
MTT 词表偏重乐器/人声/节奏，MSD 词表偏重流派/情绪/年代；两个 50 类标签头合并后，
由本模块映射为人类可读的乐器、人声、风格、情绪四组语义概念，供曲目表征与解释使用。
"""

MTT_LABELS = [
    'guitar', 'classical', 'slow', 'techno', 'strings', 'drums', 'electronic', 'rock',
    'fast', 'piano', 'ambient', 'beat', 'violin', 'vocal', 'synth', 'female', 'indian',
    'opera', 'male', 'singing', 'vocals', 'no vocals', 'harpsichord', 'loud', 'quiet',
    'flute', 'woman', 'male vocal', 'no vocal', 'pop', 'soft', 'sitar', 'solo', 'man',
    'classic', 'choir', 'voice', 'new age', 'dance', 'male voice', 'female vocal',
    'beats', 'harp', 'cello', 'no voice', 'weird', 'country', 'metal', 'female voice',
    'choral'
]

MSD_LABELS = [
    'rock', 'pop', 'alternative', 'indie', 'electronic', 'female vocalists', 'dance',
    '00s', 'alternative rock', 'jazz', 'beautiful', 'metal', 'chillout', 'male vocalists',
    'classic rock', 'soul', 'indie rock', 'Mellow', 'electronica', '80s', 'folk', '90s',
    'chill', 'instrumental', 'punk', 'oldies', 'blues', 'hard rock', 'ambient', 'acoustic',
    'experimental', 'female vocalist', 'guitar', 'Hip-Hop', '70s', 'party', 'country',
    'easy listening', 'sexy', 'catchy', 'funk', 'electro', 'heavy metal',
    'Progressive rock', '60s', 'rnb', 'indie pop', 'sad', 'House', 'happy'
]

TAG_LABELS = list(MTT_LABELS) + list(MSD_LABELS)
TAG_COUNT = 100

# 四组语义概念；每组内部顺序固定，训练表征与解释报告都依赖此顺序。
CONCEPTS = [
    # 乐器 10
    {"key": "piano", "label": "钢琴", "group": "乐器", "tags": ["piano"]},
    {"key": "guitar", "label": "吉他", "group": "乐器", "tags": ["guitar"]},
    {"key": "drums", "label": "鼓组与节拍", "group": "乐器", "tags": ["drums", "beat", "beats"]},
    {"key": "strings", "label": "弦乐", "group": "乐器", "tags": ["strings", "violin", "cello", "harp"]},
    {"key": "synth", "label": "合成器", "group": "乐器", "tags": ["synth"]},
    {"key": "flute", "label": "笛子与木管", "group": "乐器", "tags": ["flute"]},
    {"key": "sitar", "label": "西塔琴与民族拨弦", "group": "乐器", "tags": ["sitar", "indian"]},
    {"key": "harpsichord", "label": "羽管键琴", "group": "乐器", "tags": ["harpsichord"]},
    {"key": "ensemble", "label": "管弦与合唱", "group": "乐器",
     "tags": ["classical", "classic", "opera", "choir", "choral", "new age"]},
    {"key": "acoustic", "label": "原声木质感", "group": "乐器",
     "tags": ["acoustic", "guitar", "folk"]},
    # 人声 4
    {"key": "female_vocal", "label": "女声", "group": "人声",
     "tags": ["female", "woman", "female vocal", "female voice", "female vocalist", "female vocalists"]},
    {"key": "male_vocal", "label": "男声", "group": "人声",
     "tags": ["male", "man", "male vocal", "male voice", "male vocalists"]},
    {"key": "singing", "label": "人声演唱", "group": "人声",
     "tags": ["vocal", "singing", "vocals", "voice"]},
    {"key": "instrumental", "label": "纯器乐/无人声", "group": "人声",
     "tags": ["no vocals", "no vocal", "no voice", "solo", "instrumental"]},
    # 风格 10
    {"key": "classical_style", "label": "古典与古典跨界", "group": "风格",
     "tags": ["classical", "classic", "opera", "new age"]},
    {"key": "rock_metal", "label": "摇滚与金属", "group": "风格",
     "tags": ["rock", "metal", "alternative rock", "classic rock", "hard rock", "heavy metal",
              "punk", "Progressive rock", "indie rock"]},
    {"key": "pop", "label": "流行", "group": "风格",
     "tags": ["pop", "indie pop", "dance", "party", "catchy"]},
    {"key": "electronic_style", "label": "电子与舞曲", "group": "风格",
     "tags": ["electronic", "electronica", "electro", "techno", "House", "dance", "beats"]},
    {"key": "hiphop_rnb", "label": "嘻哈与节奏蓝调", "group": "风格",
     "tags": ["Hip-Hop", "rnb", "soul", "funk"]},
    {"key": "jazz_blues", "label": "爵士与蓝调", "group": "风格",
     "tags": ["jazz", "blues", "soul", "funk"]},
    {"key": "folk_country", "label": "民谣与乡村", "group": "风格",
     "tags": ["folk", "country", "acoustic"]},
    {"key": "ambient_chill", "label": "氛围与舒缓", "group": "风格",
     "tags": ["ambient", "chillout", "chill", "Mellow", "easy listening", "beautiful"]},
    {"key": "indie_alternative", "label": "独立与另类", "group": "风格",
     "tags": ["alternative", "indie", "alternative rock", "indie rock", "indie pop"]},
    {"key": "experimental_style", "label": "实验与先锋", "group": "风格",
     "tags": ["experimental", "weird"]},
    # 情绪 8
    {"key": "energetic", "label": "热烈有冲劲", "group": "情绪",
     "tags": ["fast", "loud", "dance", "party", "beat", "beats", "techno", "rock"]},
    {"key": "calm", "label": "安静松弛", "group": "情绪",
     "tags": ["slow", "quiet", "soft", "ambient", "chill", "chillout", "Mellow", "easy listening"]},
    {"key": "melancholy", "label": "忧郁感伤", "group": "情绪", "tags": ["sad", "blues"]},
    {"key": "cheerful", "label": "明亮愉悦", "group": "情绪", "tags": ["happy", "catchy", "beautiful", "party"]},
    {"key": "romantic", "label": "浪漫亲密", "group": "情绪", "tags": ["sexy", "beautiful", "soul"]},
    {"key": "nostalgic", "label": "怀旧年代感", "group": "情绪",
     "tags": ["oldies", "60s", "70s", "80s", "90s", "00s"]},
    {"key": "raw_edgy", "label": "粗粝锋利", "group": "情绪",
     "tags": ["punk", "metal", "heavy metal", "hard rock", "weird", "experimental"]},
    {"key": "dreamy", "label": "梦幻漂浮", "group": "情绪",
     "tags": ["ambient", "new age", "chillout", "Mellow", "beautiful", "easy listening"]},
]
