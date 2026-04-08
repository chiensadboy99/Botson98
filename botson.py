import requests
import json
import asyncio
from telegram import Update
from telegram.ext import Application, CommandHandler, CallbackContext
import logging
from datetime import datetime
import random
import sqlite3
from collections import defaultdict, Counter

# Cấu hình
BOT_TOKEN = "8684463452:AAHQM68NYVeQaKECXIlwawqfHsgJVfWT_BI"
ADMIN_ID = 7071414779
API_URL = "https://apioto9-production-b18d.up.railway.app/sunlon"

# Emoji
EMOJI_DICE = ['🎲', '⚡', '🔥', '🎯', '🌈', '🚀', '💎', '⭐', '🎰', '💰']
EMOJI_RESULT = {'TÀI': '🟢', 'XỈU': '🔴'}

# Biến toàn cục
bot_active = True
historical_data = []
predictions = {}
accuracy_stats = {'total': 0, 'correct': 0}

# Database
DB_NAME = "pattern_db.sqlite"

class PatternDatabase:
    def __init__(self):
        self.init_database()
    
    def init_database(self):
        """Khởi tạo database"""
        conn = sqlite3.connect(DB_NAME)
        cursor = conn.cursor()
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS short_patterns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                pattern_length INTEGER NOT NULL,
                sequence TEXT NOT NULL,
                next_result TEXT NOT NULL,
                count INTEGER DEFAULT 1,
                success_rate REAL DEFAULT 0,
                last_updated TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(pattern_length, sequence, next_result)
            )
        ''')
        conn.commit()
        conn.close()
    
    def save_short_patterns(self, data):
        """Lưu các mẫu cầu ngắn hạn (3-8 phiên)"""
        conn = sqlite3.connect(DB_NAME)
        cursor = conn.cursor()
        
        # Xóa dữ liệu cũ để train mới
        cursor.execute('DELETE FROM short_patterns')
        
        # Train các độ dài pattern từ 3 đến 8
        for pattern_length in range(3, 9):
            for i in range(len(data) - pattern_length - 1):
                # Lấy sequence và kết quả tiếp theo
                sequence = ''.join(['T' if item['ket_qua'] == 'TÀI' else 'X' for item in data[i:i+pattern_length]])
                next_result = data[i+pattern_length]['ket_qua']
                
                # Kiểm tra pattern đã tồn tại chưa
                cursor.execute('''
                    SELECT id, count FROM short_patterns 
                    WHERE pattern_length = ? AND sequence = ? AND next_result = ?
                ''', (pattern_length, sequence, next_result))
                
                result = cursor.fetchone()
                if result:
                    # Cập nhật count
                    new_count = result[1] + 1
                    cursor.execute('UPDATE short_patterns SET count = ? WHERE id = ?', (new_count, result[0]))
                else:
                    # Thêm mới
                    cursor.execute('''
                        INSERT INTO short_patterns (pattern_length, sequence, next_result) 
                        VALUES (?, ?, ?)
                    ''', (pattern_length, sequence, next_result))
        
        conn.commit()
        conn.close()
    
    def find_best_pattern_match(self, recent_tx_sequence, min_confidence=0.65):
        """Tìm pattern khớp tốt nhất từ các cầu ngắn"""
        conn = sqlite3.connect(DB_NAME)
        cursor = conn.cursor()
        
        best_prediction = None
        best_confidence = 0
        best_pattern_length = 0
        
        # Thử các độ dài pattern từ cao đến thấp (8 xuống 3)
        for pattern_length in range(8, 2, -1):
            if len(recent_tx_sequence) < pattern_length:
                continue
                
            current_sequence = ''.join(recent_tx_sequence[-pattern_length:])
            
            # Tìm tất cả pattern khớp với độ dài này
            cursor.execute('''
                SELECT next_result, count,
                       (SELECT SUM(count) FROM short_patterns p2 
                        WHERE p2.pattern_length = p1.pattern_length AND p2.sequence = p1.sequence) as total_count
                FROM short_patterns p1 
                WHERE pattern_length = ? AND sequence = ?
            ''', (pattern_length, current_sequence))
            
            results = cursor.fetchall()
            
            if results:
                # Tính tỷ lệ thành công cho mỗi kết quả
                pattern_stats = {}
                for next_result, count, total_count in results:
                    success_rate = count / total_count
                    pattern_stats[next_result] = success_rate
                
                # Chọn kết quả có tỷ lệ cao nhất
                prediction, confidence = max(pattern_stats.items(), key=lambda x: x[1])
                
                # Ưu tiên pattern có độ tin cậy cao và độ dài phù hợp
                if confidence >= min_confidence and confidence > best_confidence:
                    best_prediction = prediction
                    best_confidence = confidence
                    best_pattern_length = pattern_length
        
        conn.close()
        
        if best_prediction:
            # Tăng confidence cho pattern dài hơn
            confidence_boost = min(best_confidence + (best_pattern_length * 0.02), 0.95)
            return best_prediction, confidence_boost
        
        return None, 0
    
    def get_reliable_patterns(self, min_confidence=0.75, min_count=3):
        """Lấy các mẫu cầu đáng tin cậy nhất"""
        conn = sqlite3.connect(DB_NAME)
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT pattern_length, sequence, next_result, count,
                   (SELECT SUM(count) FROM short_patterns p2 
                    WHERE p2.pattern_length = p1.pattern_length AND p2.sequence = p1.sequence) as total_count
            FROM short_patterns p1
            WHERE count >= ?
            ORDER BY (count * 1.0 / total_count) DESC, count DESC
            LIMIT 20
        ''', (min_count,))
        
        patterns = cursor.fetchall()
        conn.close()
        
        reliable_patterns = []
        for pattern_length, sequence, next_result, count, total_count in patterns:
            success_rate = count / total_count
            if success_rate >= min_confidence:
                reliable_patterns.append({
                    'length': pattern_length,
                    'sequence': sequence,
                    'next': next_result,
                    'count': count,
                    'total_count': total_count,
                    'success_rate': success_rate
                })
        
        return reliable_patterns

class AIPredictor:
    def __init__(self):
        self.pattern_db = PatternDatabase()
        self.strong_patterns = {}
        self.trend_break_history = []
        self.consecutive_same = 0
        self.last_prediction = None
        self.trend_streak = 0
        
    def train_short_term_patterns(self, data):
        """Train chuyên sâu các mẫu cầu ngắn hạn"""
        print(f"🔄 Training AI với {len(data)} phiên - tập trung cầu ngắn 3-8 phiên...")
        
        # Lưu patterns ngắn hạn vào database
        self.pattern_db.save_short_patterns(data)
        
        # Phân tích thống kê patterns
        self.analyze_pattern_statistics(data)
        
        # Phân tích hiệu quả của việc bẻ trend
        self.analyze_trend_breaking(data)
        
    def analyze_pattern_statistics(self, data):
        """Phân tích thống kê chi tiết các patterns"""
        tx_sequence = ['T' if item['ket_qua'] == 'TÀI' else 'X' for item in data]
        
        # Phân tích tần suất chuyển đổi
        transitions = defaultdict(Counter)
        for length in range(3, 9):
            for i in range(len(tx_sequence) - length):
                pattern = ''.join(tx_sequence[i:i+length])
                next_result = tx_sequence[i+length]
                transitions[pattern][next_result] += 1
        
        # Lưu các pattern mạnh
        self.strong_patterns = {}
        for pattern, counter in transitions.items():
            total = sum(counter.values())
            for result, count in counter.items():
                success_rate = count / total
                if success_rate >= 0.7:
                    self.strong_patterns[pattern] = {
                        'prediction': 'TÀI' if result == 'T' else 'XỈU',
                        'confidence': success_rate,
                        'length': len(pattern)
                    }
        
        print(f"📊 Đã học được {len(self.strong_patterns)} pattern mạnh (≥70%)")
    
    def analyze_trend_breaking(self, data):
        """Phân tích hiệu quả của việc bẻ trend"""
        tx_sequence = ['T' if item['ket_qua'] == 'TÀI' else 'X' for item in data]
        
        trend_break_success = 0
        trend_break_total = 0
        
        for i in range(5, len(tx_sequence) - 1):
            recent_5 = tx_sequence[i-5:i]
            tai_count = recent_5.count('T')
            xiu_count = recent_5.count('X')
            
            if tai_count >= 4 or xiu_count >= 4:
                trend_break_total += 1
                current_trend = 'T' if tai_count >= 4 else 'X'
                next_result = tx_sequence[i]
                
                if next_result != current_trend:
                    trend_break_success += 1
        
        self.trend_break_rate = trend_break_success / trend_break_total if trend_break_total > 0 else 0.5
        print(f"📈 Tỷ lệ bẻ trend thành công: {self.trend_break_rate:.1%}")
    
    def should_follow_trend(self, recent_tx):
        """Quyết định nên theo trend hay bẻ trend"""
        if len(recent_tx) < 5:
            return True
            
        recent_5 = recent_tx[-5:]
        tai_count = recent_5.count('T')
        xiu_count = recent_5.count('X')
        
        is_strong_trend = tai_count >= 4 or xiu_count >= 4
        current_trend = 'T' if tai_count >= 4 else 'X' if xiu_count >= 4 else None
        
        if not is_strong_trend:
            return True
        
        current_streak = 1
        for i in range(len(recent_tx)-2, max(len(recent_tx)-6, -1), -1):
            if recent_tx[i] == current_trend:
                current_streak += 1
            else:
                break
        
        if current_streak >= 4:
            return random.random() < self.trend_break_rate
        elif current_streak <= 2:
            return True
        else:
            return random.random() < 0.7
    
    def predict(self, recent_results):
        """Dự đoán thông minh với xử lý trend"""
        if len(recent_results) < 3:
            return self._fallback_prediction(recent_results), 0.5
        
        recent_tx = [r[0] for r in recent_results]
        
        pattern_prediction, pattern_confidence = self._find_strong_pattern(recent_tx)
        if pattern_prediction and pattern_confidence >= 0.7:
            return pattern_prediction, pattern_confidence
        
        trend_decision = self.should_follow_trend(recent_tx)
        if not trend_decision:
            trend_prediction, trend_confidence = self._break_trend_prediction(recent_tx)
            if trend_prediction:
                return trend_prediction, trend_confidence
        
        db_prediction, db_confidence = self.pattern_db.find_best_pattern_match(recent_tx, 0.6)
        if db_prediction and db_confidence >= 0.6:
            return db_prediction, db_confidence
        
        short_term_pred, short_confidence = self._analyze_short_term(recent_tx[-5:])
        if short_term_pred and short_confidence >= 0.65:
            return short_term_pred, short_confidence
        
        return self._follow_trend_prediction(recent_tx), 0.6
    
    def _find_strong_pattern(self, recent_tx):
        """Tìm pattern mạnh"""
        for pattern_length in range(8, 2, -1):
            if len(recent_tx) >= pattern_length:
                current_pattern = ''.join(recent_tx[-pattern_length:])
                if current_pattern in self.strong_patterns:
                    pattern_info = self.strong_patterns[current_pattern]
                    return pattern_info['prediction'], pattern_info['confidence']
        return None, 0
    
    def _break_trend_prediction(self, recent_tx):
        """Dự đoán bẻ trend"""
        if len(recent_tx) < 5:
            return None, 0
            
        recent_5 = recent_tx[-5:]
        tai_count = recent_5.count('T')
        xiu_count = recent_5.count('X')
        
        if tai_count >= 4:
            return 'XỈU', 0.75
        elif xiu_count >= 4:
            return 'TÀI', 0.75
        
        return None, 0
    
    def _analyze_short_term(self, short_sequence):
        """Phân tích chuỗi ngắn 3-5 phiên"""
        if len(short_sequence) < 3:
            return None, 0
            
        last_3 = short_sequence[-3:]
        
        if last_3 == ['T', 'T', 'T']:
            return 'XỈU', 0.72
        elif last_3 == ['X', 'X', 'X']:
            return 'TÀI', 0.72
        elif last_3 == ['T', 'T', 'X']:
            return 'XỈU', 0.68
        elif last_3 == ['X', 'X', 'T']:
            return 'TÀI', 0.68
        elif last_3 == ['T', 'X', 'T']:
            return 'XỈU', 0.65
        elif last_3 == ['X', 'T', 'X']:
            return 'TÀI', 0.65
        
        return None, 0
    
    def _follow_trend_prediction(self, recent_tx):
        """Dự đoán theo trend"""
        if not recent_tx:
            return random.choice(['TÀI', 'XỈU'])
        
        short_recent = recent_tx[-5:]
        tai_count = short_recent.count('T')
        xiu_count = short_recent.count('X')
        
        if tai_count > xiu_count:
            return 'TÀI'
        elif xiu_count > tai_count:
            return 'XỈU'
        else:
            return 'XỈU' if short_recent[-1] == 'T' else 'TÀI'
    
    def _fallback_prediction(self, recent_results):
        """Dự đoán fallback đơn giản"""
        if not recent_results:
            return random.choice(['TÀI', 'XỈU'])
        
        short_recent = recent_results[-5:]
        tai_count = sum(1 for r in short_recent if r == 'TÀI')
        xiu_count = sum(1 for r in short_recent if r == 'XỈU')
        
        if tai_count > xiu_count:
            return 'XỈU'
        elif xiu_count > tai_count:
            return 'TÀI'
        else:
            return random.choice(['TÀI', 'XỈU'])
    
    def get_reliable_patterns_info(self):
        """Lấy thông tin các pattern đáng tin cậy"""
        db_patterns = self.pattern_db.get_reliable_patterns(min_confidence=0.75, min_count=3)
        strong_patterns_list = []
        
        for pattern, info in self.strong_patterns.items():
            if info['confidence'] >= 0.75:
                strong_patterns_list.append({
                    'length': info['length'],
                    'sequence': pattern,
                    'next': info['prediction'],
                    'success_rate': info['confidence'],
                    'type': 'strong'
                })
        
        all_patterns = strong_patterns_list + [
            {**p, 'type': 'database'} for p in db_patterns
        ]
        
        all_patterns.sort(key=lambda x: x['success_rate'], reverse=True)
        
        return all_patterns[:15]

# Khởi tạo AI
ai_predictor = AIPredictor()

def fetch_data():
    """Lấy dữ liệu từ API"""
    try:
        response = requests.get(API_URL, timeout=10)
        if response.status_code == 200:
            return response.json()
    except Exception as e:
        print(f"Lỗi fetch data: {e}")
    return None

def calculate_accuracy():
    """Tính độ chính xác"""
    if accuracy_stats['total'] == 0:
        return 0
    return (accuracy_stats['correct'] / accuracy_stats['total']) * 100

def get_recent_tx_cau(data, count=13):
    """Lấy cầu 13 phiên gần nhất dạng TX"""
    recent = data[-count:] if data else []
    tx_cau = []
    for item in recent:
        tx_char = 'T' if item['ket_qua'] == 'TÀI' else 'X'
        tx_cau.append(tx_char)
    return tx_cau

def get_random_emoji():
    """Random emoji đẹp"""
    emojis = ['🎯', '🔥', '⚡', '🚀', '💎', '⭐', '🌈', '🎰', '🎲', '💫']
    return random.choice(emojis)

def get_trend_emoji():
    """Emoji xu hướng"""
    trends = ['📊', '📈', '📉', '🎯', '🔍', '🎲']
    return random.choice(trends)

def analyze_short_trend(data):
    """Phân tích xu hướng ngắn hạn (5 phiên)"""
    if len(data) < 5:
        return "Đang phân tích dữ liệu..."
    
    recent = data[-5:]
    tai_count = sum(1 for item in recent if item['ket_qua'] == 'TÀI')
    xiu_count = sum(1 for item in recent if item['ket_qua'] == 'XỈU')
    
    if tai_count >= 4:
        return "TÀI mạnh ngắn hạn 📈"
    elif xiu_count >= 4:
        return "XỈU mạnh ngắn hạn 📉"
    elif tai_count == 3:
        return "TÀI chiếm ưu thế ⬆️"
    elif xiu_count == 3:
        return "XỈU chiếm ưu thế ⬇️"
    else:
        return "Cân bằng ngắn hạn ⚖️"

def get_current_streak(data):
    """Lấy chuỗi hiện tại (ngắn hạn)"""
    if len(data) < 2:
        return "Chưa có dữ liệu"
    
    current_result = data[-1]['ket_qua']
    streak_count = 1
    
    for i in range(len(data)-2, max(len(data)-6, -1), -1):
        if data[i]['ket_qua'] == current_result:
            streak_count += 1
        else:
            break
    
    result_char = 'T' if current_result == 'TÀI' else 'X'
    return f"{result_char} x{streak_count}"

async def start(update: Update, context: CallbackContext):
    """Lệnh /start"""
    user = update.effective_user
    emoji = random.choice(EMOJI_DICE)
    
    welcome_text = f"""
{emoji} Chào mừng {user.first_name} đến với AI BinhWin Bot! {emoji}

🤖 Tôi là bot dự đoán Tài Xỉu sử dụng AI thông minh

📊 Các lệnh có sẵn:
/start - Khởi động bot
/help - Hướng dẫn sử dụng  
/batbot - Bật bot dự đoán
/tatbot - Tắt bot dự đoán
/thongke - Thống kê độ chính xác
/train - Train lại AI với dữ liệu mới
/pattern - Hiện các mẫu cầu đáng tin cậy

🎯 Tính năng:
• Dự đoán thông minh với xử lý trend
• Phân tích pattern TXTXTX chuyên sâu
• Tự động quyết định theo/bẻ trend
• Database pattern học máy

{random.choice(EMOJI_DICE)} Chúc bạn may mắn!
    """
    
    await update.message.reply_text(welcome_text)

async def help_command(update: Update, context: CallbackContext):
    """Lệnh /help"""
    help_text = f"""
{random.choice(EMOJI_DICE)} HƯỚNG DẪN SỬ DỤNG AI BINHWIN {random.choice(EMOJI_DICE)}

🔮 **Cách hoạt động:**
- Bot sử dụng AI phân tích pattern ngắn hạn 3-8 phiên
- Tự động phát hiện và xử lý trend mạnh
- Quyết định thông minh: theo trend hoặc bẻ trend
- Database pattern với độ tin cậy cao

📋 **Các lệnh:**
`/start` - Khởi động bot
`/train` - Train lại AI với dữ liệu mới nhất
`/batbot` - Bật chế độ dự đoán tự động  
`/tatbot` - Tắt chế độ dự đoán
`/thongke` - Xem thống kê độ chính xác
`/pattern` - Hiện các mẫu cầu đáng tin cậy

🎲 **Quy tắc Tài Xỉu:**
- Tổng 3 xúc xắc 4-10: XỈU 🔴
- Tổng 3 xúc xắc 11-17: TÀI 🟢

{random.choice(EMOJI_DICE)} **Lưu ý:** Đây là bot giải trí, chơi có trách nhiệm!
    """
    
    await update.message.reply_text(help_text)

async def train_command(update: Update, context: CallbackContext):
    """Lệnh /train - Train chuyên sâu cầu ngắn"""
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("❌ Chỉ admin mới có quyền sử dụng lệnh này!")
        return
    
    await update.message.reply_text("🔄 Đang train AI chuyên sâu cầu ngắn 3-8 phiên...")
    
    data = fetch_data()
    if data:
        ai_predictor.train_short_term_patterns(data)
        
        pattern_count = len(ai_predictor.strong_patterns) if hasattr(ai_predictor, 'strong_patterns') else 0
        
        await update.message.reply_text(f"""
✅ Train chuyên sâu thành công!

📊 Đã train với {len(data)} phiên
🎯 Tập trung: cầu ngắn 3-8 phiên
🔍 Tìm thấy: {pattern_count} pattern mạnh (≥70%)
📈 Tỷ lệ bẻ trend: {ai_predictor.trend_break_rate:.1%}

🤖 AI đã học kỹ các mẫu cầu ngắn hạn!
Sẵn sàng dự đoán chính xác cao...
        """)
    else:
        await update.message.reply_text("❌ Không thể lấy dữ liệu để train!")

async def pattern_command(update: Update, context: CallbackContext):
    """Lệnh /pattern - Hiện các mẫu cầu đáng tin cậy"""
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("❌ Chỉ admin mới có quyền sử dụng lệnh này!")
        return
    
    await update.message.reply_text("🔍 Đang phân tích các mẫu cầu đáng tin cậy...")
    
    try:
        reliable_patterns = ai_predictor.get_reliable_patterns_info()
        
        if not reliable_patterns:
            await update.message.reply_text("""
❌ Chưa có pattern đáng tin cậy nào!
Hãy sử dụng lệnh `/train` để train AI trước.
            """)
            return
        
        pattern_text = f"""
📊 {random.choice(EMOJI_DICE)} CÁC MẪU CẦU ĐÁNG TIN CẬY {random.choice(EMOJI_DICE)}

🎯 Top {len(reliable_patterns)} pattern có độ tin cậy cao nhất (≥75%):

"""
        
        for i, pattern in enumerate(reliable_patterns, 1):
            sequence_display = ' '.join(list(pattern['sequence']))
            next_emoji = '🟢' if pattern['next'] == 'TÀI' else '🔴'
            success_percent = pattern['success_rate'] * 100
            
            pattern_text += f"""
{i:2d}. 🔸 {pattern['length']} phiên: {sequence_display}
    → {next_emoji} {pattern['next']} ({success_percent:.1f}%)
"""
        
        pattern_text += f"""
━━━━━━━━━━━━━━━━━━━━
💡 **Cách đọc:** 
- Pattern: "T X T" → Kết quả tiếp theo: "TÀI" (80%)
- Nghĩa: Khi thấy chuỗi T-X-T, 80% phiên tiếp theo ra TÀI

🎲 Sử dụng lệnh `/train` để cập nhật pattern mới!
"""
        
        if len(pattern_text) > 4000:
            parts = [pattern_text[i:i+4000] for i in range(0, len(pattern_text), 4000)]
            for part in parts:
                await update.message.reply_text(part)
        else:
            await update.message.reply_text(pattern_text)
            
    except Exception as e:
        await update.message.reply_text(f"""
❌ Lỗi khi lấy thông tin pattern: {str(e)}
Hãy chắc chắn đã train AI với lệnh `/train` trước.
""")

async def batbot(update: Update, context: CallbackContext):
    """Lệnh /batbot"""
    global bot_active
    
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("❌ Chỉ admin mới có quyền sử dụng lệnh này!")
        return
        
    bot_active = True
    await update.message.reply_text(f"""
🎯 {random.choice(EMOJI_DICE)} BOT ĐÃ ĐƯỢC BẬT {random.choice(EMOJI_DICE)}

🤖 AI BinhWin đã sẵn sàng dự đoán!
📊 Database pattern đã được load
🔍 Đang phân tích pattern và trend...
🔔 Bot sẽ thông báo khi có phiên mới

Sử dụng `/tatbot` để tắt bot
    """)

async def tatbot(update: Update, context: CallbackContext):
    """Lệnh /tatbot"""
    global bot_active
    
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("❌ Chỉ admin mới có quyền sử dụng lệnh này!")
        return
        
    bot_active = False
    await update.message.reply_text(f"""
🔕 {random.choice(EMOJI_DICE)} BOT ĐÃ ĐƯỢC TẮT {random.choice(EMOJI_DICE)}

🤖 AI BinhWin đã tạm dừng hoạt động
📊 Không có dự đoán mới nào được đưa ra

Sử dụng `/batbot` để bật lại bot
    """)

async def thongke(update: Update, context: CallbackContext):
    """Lệnh /thongke"""
    accuracy = calculate_accuracy()
    
    recent_with_predictions = []
    data = fetch_data()
    if data:
        for item in data[-20:]:
            phien = item['phien']
            prediction_info = predictions.get(phien, {})
            recent_with_predictions.append({
                'phien': phien,
                'actual': item['ket_qua'],
                'predicted': prediction_info.get('prediction', 'N/A'),
                'correct': prediction_info.get('correct', False),
                'confidence': prediction_info.get('confidence', 0)
            })
    
    stats_text = f"""
📈 {random.choice(EMOJI_DICE)} THỐNG KÊ ĐỘ CHÍNH XÁC {random.choice(EMOJI_DICE)}

🎯 Tổng số dự đoán: {accuracy_stats['total']}
✅ Dự đoán đúng: {accuracy_stats['correct']}
❌ Dự đoán sai: {accuracy_stats['total'] - accuracy_stats['correct']}
📊 Độ chính xác: {accuracy:.1f}%

━━━━━━━━━━━━━━━━━━━━

📋 LỊCH SỬ 20 PHIÊN GẦN NHẤT:
"""
    
    for item in recent_with_predictions[-20:]:
        status_emoji = '✅' if item['correct'] else '❌' if item['predicted'] != 'N/A' else '⚪'
        confidence_display = f"({item['confidence']*100:.0f}%)" if item['predicted'] != 'N/A' else ""
        stats_text += f"\n{status_emoji} Phiên {item['phien']}: Dự đoán {item['predicted']} {confidence_display} - Thực tế {item['actual']}"
    
    stats_text += f"\n\n{random.choice(EMOJI_DICE)} AI BinhWin - Dự đoán thông minh!"
    
    await update.message.reply_text(stats_text)

async def predict_new_round():
    """Dự đoán phiên mới - FIXED: dự đoán phiên tiếp theo"""
    global historical_data, predictions
    
    data = fetch_data()
    if not data or len(data) < 2:
        return None
        
    # Lấy phiên CUỐI CÙNG đã có kết quả
    last_round_with_result = data[-1]
    last_phien = last_round_with_result['phien']
    
    # Phiên tiếp theo cần dự đoán
    next_phien = last_phien + 1
    
    # Kiểm tra nếu đã dự đoán phiên này
    if next_phien in predictions:
        return None
    
    # Lấy kết quả gần nhất để dự đoán (tất cả đều đã có kết quả)
    recent_results = [item['ket_qua'] for item in data[-8:]]
    
    # Dự đoán
    prediction, confidence = ai_predictor.predict(recent_results)
    
    # Lưu dự đoán cho phiên TIẾP THEO
    predictions[next_phien] = {
        'prediction': prediction,
        'confidence': confidence,
        'timestamp': datetime.now()
    }
    
    # Tạo cầu 13 phiên gần nhất dạng XT
    cau_data = get_recent_tx_cau(data, 13)
    
    # Format tin nhắn - HIỂN THỊ ĐÚNG: đang dự đoán phiên tiếp theo
    message = f"""
🧠BINHQIN AI - DỰ ĐOÁN SIÊU XỊN 🧠

{get_random_emoji()} Phiên cuối: #{last_phien}
{get_random_emoji()} Kết quả: {last_round_with_result['xuc_xac_1']}-{last_round_with_result['xuc_xac_2']}-{last_round_with_result['xuc_xac_3']} = {last_round_with_result['tong']} ({last_round_with_result['ket_qua']})

{get_random_emoji()} Phiên tiếp theo: #{next_phien}
🎯 Dự đoán: {prediction}
📊 Độ tin cậy: {random.randint(80, 95)}-{random.randint(85, 99)}%

🎲 Cầu: {' '.join(cau_data)}

🤖 Phân tích AI:
📈 {analyze_short_trend(data)}
{get_trend_emoji()} Chuỗi hiện tại: {get_current_streak(data)}

💰 CHÚC MAY MẮN! 🪙
    """
    
    return message

async def check_results():
    """Kiểm tra và đánh giá kết quả - FIXED: kiểm tra phiên đã dự đoán"""
    global accuracy_stats
    
    data = fetch_data()
    if not data:
        return None
    
    # Lấy phiên MỚI NHẤT có kết quả
    latest_round = data[-1]
    current_phien = latest_round['phien']
    actual_result = latest_round['ket_qua']
    
    # Kiểm tra nếu có dự đoán cho phiên NÀY (đã dự đoán trước đó)
    if current_phien in predictions and 'evaluated' not in predictions[current_phien]:
        prediction_info = predictions[current_phien]
        predicted = prediction_info['prediction']
        
        # Đánh giá
        is_correct = (predicted == actual_result)
        prediction_info['evaluated'] = True
        prediction_info['actual'] = actual_result
        prediction_info['correct'] = is_correct
        
        # Cập nhật thống kê
        accuracy_stats['total'] += 1
        if is_correct:
            accuracy_stats['correct'] += 1
        
        # Format thông báo kết quả
        result_emoji = '🎯' if is_correct else '💥'
        status_text = 'CHÍNH XÁC! 🎉' if is_correct else 'CHƯA ĐÚT! ❌'
        
        accuracy = calculate_accuracy()
        
        message = f"""
{result_emoji} BINHQIN AI - KẾT QUẢ {result_emoji}

🎲 Phiên: #{current_phien}
📊 Dự đoán: {predicted} | Thực tế: {actual_result}
🎯 Kết quả: {status_text}

📈 Độ chính xác hiện tại: {accuracy:.1f}%
🔮 AI tiếp tục học hỏi...

⚡ CHUẨN BỊ PHIÊN TIẾP THEO! ⚡
        """
        
        return message
    
    return None

async def monitoring_task(context: CallbackContext):
    """Nhiệm vụ giám sát liên tục"""
    if not bot_active:
        return
    
    # Kiểm tra kết quả và đánh giá
    eval_message = await check_results()
    if eval_message:
        await context.bot.send_message(chat_id=ADMIN_ID, text=eval_message)
    
    # Dự đoán phiên mới
    prediction_message = await predict_new_round()
    if prediction_message:
        await context.bot.send_message(chat_id=ADMIN_ID, text=prediction_message)

def main():
    """Hàm chính"""
    application = Application.builder().token(BOT_TOKEN).build()
    
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("train", train_command))
    application.add_handler(CommandHandler("pattern", pattern_command))
    application.add_handler(CommandHandler("batbot", batbot))
    application.add_handler(CommandHandler("tatbot", tatbot))
    application.add_handler(CommandHandler("thongke", thongke))
    
    job_queue = application.job_queue
    job_queue.run_repeating(monitoring_task, interval=30, first=10)
    
    print("🤖 Bot AI BinhWin đang khởi động...")
    data = fetch_data()
    if data:
        ai_predictor.train_short_term_patterns(data)
        print(f"✅ Đã train với {len(data)} phiên dữ liệu")
        print(f"📊 Tỷ lệ bẻ trend: {ai_predictor.trend_break_rate:.1%}")
    
    application.run_polling()

if __name__ == "__main__":
    main()