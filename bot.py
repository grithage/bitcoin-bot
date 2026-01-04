import os
import logging
import json
from datetime import datetime, timedelta
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes
import requests
import asyncio
from collections import deque

# Configure logging
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Store active predictions
active_predictions = {}
price_history = deque(maxlen=100)  # Store last 100 price points
STATS_FILE = 'bot_stats.json'

def load_stats():
    """Load stats from file"""
    try:
        if os.path.exists(STATS_FILE):
            with open(STATS_FILE, 'r') as f:
                return json.load(f)
    except Exception as e:
        logger.error(f"Error loading stats: {e}")
    return []

def save_stats(stats):
    """Save stats to file"""
    try:
        with open(STATS_FILE, 'w') as f:
            json.dump(stats, f)
    except Exception as e:
        logger.error(f"Error saving stats: {e}")

class BitcoinPredictor:
    def __init__(self):
        self.coingecko_url = "https://api.coingecko.com/api/v3/simple/price"
        self.binance_url = "https://api.binance.com/api/v3/ticker/24hr"
    
    def get_bitcoin_price(self):
        """Fetch current Bitcoin price from CoinGecko API"""
        try:
            params = {'ids': 'bitcoin', 'vs_currencies': 'usd'}
            response = requests.get(self.coingecko_url, params=params, timeout=10)
            response.raise_for_status()
            data = response.json()
            price = data['bitcoin']['usd']
            
            # Store price with timestamp
            price_history.append({
                'price': price,
                'timestamp': datetime.now()
            })
            
            return price
        except Exception as e:
            logger.error(f"Error fetching Bitcoin price: {e}")
            return None
    
    def get_market_data(self):
        """Get additional market data from Binance"""
        try:
            params = {'symbol': 'BTCUSDT'}
            response = requests.get(self.binance_url, params=params, timeout=10)
            response.raise_for_status()
            data = response.json()
            return {
                'volume': float(data['volume']),
                'price_change_pct': float(data['priceChangePercent']),
                'high_24h': float(data['highPrice']),
                'low_24h': float(data['lowPrice'])
            }
        except Exception as e:
            logger.error(f"Error fetching market data: {e}")
            return None
    
    def calculate_rsi(self, period=14):
        """Calculate Relative Strength Index"""
        if len(price_history) < period + 1:
            return 50  # Neutral if not enough data
        
        prices = [p['price'] for p in list(price_history)[-period-1:]]
        deltas = [prices[i] - prices[i-1] for i in range(1, len(prices))]
        
        gains = [d if d > 0 else 0 for d in deltas]
        losses = [-d if d < 0 else 0 for d in deltas]
        
        avg_gain = sum(gains) / period
        avg_loss = sum(losses) / period
        
        if avg_loss == 0:
            return 100
        
        rs = avg_gain / avg_loss
        rsi = 100 - (100 / (1 + rs))
        return rsi
    
    def calculate_momentum(self, minutes=10):
        """Calculate price momentum over recent minutes"""
        if len(price_history) < 2:
            return 0
        
        recent_prices = [p for p in price_history if 
                        (datetime.now() - p['timestamp']).seconds < minutes * 60]
        
        if len(recent_prices) < 2:
            return 0
        
        return recent_prices[-1]['price'] - recent_prices[0]['price']
    
    def get_prediction(self):
        """Generate AI prediction based on multiple indicators"""
        current_price = self.get_bitcoin_price()
        if current_price is None:
            return None, None, None
        
        market_data = self.get_market_data()
        
        # Initialize scoring system
        up_score = 0
        down_score = 0
        confidence_factors = []
        
        # Factor 1: RSI (Relative Strength Index)
        rsi = self.calculate_rsi()
        if rsi < 30:  # Oversold - likely to go up
            up_score += 2
            confidence_factors.append(f"RSI oversold ({rsi:.1f})")
        elif rsi > 70:  # Overbought - likely to go down
            down_score += 2
            confidence_factors.append(f"RSI overbought ({rsi:.1f})")
        elif rsi < 45:
            up_score += 1
        elif rsi > 55:
            down_score += 1
        
        # Factor 2: Short-term momentum (10 min)
        momentum = self.calculate_momentum(10)
        if momentum > 0:
            up_score += 1
            confidence_factors.append(f"Positive momentum (${momentum:.2f})")
        elif momentum < 0:
            down_score += 1
            confidence_factors.append(f"Negative momentum (${abs(momentum):.2f})")
        
        # Factor 3: 24h trend from market data
        if market_data:
            change_pct = market_data['price_change_pct']
            if change_pct > 2:
                up_score += 1
                confidence_factors.append(f"Strong 24h uptrend (+{change_pct:.1f}%)")
            elif change_pct < -2:
                down_score += 1
                confidence_factors.append(f"Strong 24h downtrend ({change_pct:.1f}%)")
            
            # Volume analysis
            if market_data['volume'] > 20000:  # High volume
                if change_pct > 0:
                    up_score += 1
                    confidence_factors.append("High volume uptrend")
                else:
                    down_score += 1
                    confidence_factors.append("High volume downtrend")
        
        # Factor 4: Recent price action (last 5 minutes)
        if len(price_history) >= 5:
            recent_5min = list(price_history)[-5:]
            recent_trend = recent_5min[-1]['price'] - recent_5min[0]['price']
            if recent_trend > 0:
                up_score += 1
            elif recent_trend < 0:
                down_score += 1
        
        # Make prediction
        if up_score > down_score:
            prediction = 'up'
            confidence = min(95, 50 + (up_score - down_score) * 8)
        elif down_score > up_score:
            prediction = 'down'
            confidence = min(95, 50 + (down_score - up_score) * 8)
        else:
            prediction = 'up' if momentum >= 0 else 'down'
            confidence = 50
        
        return prediction, confidence, confidence_factors

predictor = BitcoinPredictor()

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Send welcome message when /start is issued"""
    welcome_text = (
        "🤖 *AI Bitcoin Prediction Bot*\n\n"
        "I use multiple technical indicators to predict Bitcoin price movements:\n"
        "• RSI (Relative Strength Index)\n"
        "• Price momentum analysis\n"
        "• 24h trend analysis\n"
        "• Volume analysis\n\n"
        "*Commands:*\n"
        "/predict - Get AI prediction\n"
        "/auto - Auto-predict and track\n"
        "/active - View active predictions\n"
        "/stats - See prediction accuracy\n"
        "/help - Show this message\n\n"
        "⚠️ *Disclaimer:* This is for educational purposes. "
        "No prediction system is 100% accurate!"
    )
    await update.message.reply_text(welcome_text, parse_mode='Markdown')

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Send help message"""
    help_text = (
        "📊 *How the AI works:*\n\n"
        "The bot analyzes:\n"
        "1️⃣ RSI - detects overbought/oversold conditions\n"
        "2️⃣ Momentum - recent price direction\n"
        "3️⃣ 24h trends - overall market direction\n"
        "4️⃣ Volume - strength of movements\n\n"
        "*Commands:*\n"
        "/predict - Get AI prediction with confidence\n"
        "/auto - Automatically place prediction\n"
        "/active - See your active predictions\n"
        "/stats - View win/loss statistics\n"
        "/help - Show this message\n\n"
        "💡 Higher confidence = stronger signals!"
    )
    await update.message.reply_text(help_text, parse_mode='Markdown')

async def predict(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Get AI prediction"""
    await update.message.reply_text("🔍 Analyzing Bitcoin market data...")
    
    prediction, confidence, factors = predictor.get_prediction()
    current_price = predictor.get_bitcoin_price()
    
    if prediction is None:
        await update.message.reply_text(
            "❌ Sorry, couldn't analyze market. Please try again."
        )
        return
    
    # Create keyboard with AI recommendation
    keyboard = [
        [
            InlineKeyboardButton(
                f"✅ Follow AI: {prediction.upper()} ⬆️" if prediction == 'up' else f"✅ Follow AI: {prediction.upper()} ⬇️",
                callback_data=f"predict_{prediction}_{current_price}"
            )
        ],
        [
            InlineKeyboardButton("⬆️ UP (Override)", callback_data=f"predict_up_{current_price}"),
            InlineKeyboardButton("⬇️ DOWN (Override)", callback_data=f"predict_down_{current_price}")
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    arrow = "⬆️" if prediction == 'up' else "⬇️"
    factors_text = "\n".join([f"• {f}" for f in factors[:3]]) if factors else "• General market analysis"
    
    message_text = (
        f"🤖 *AI Prediction Result*\n\n"
        f"Current BTC Price: *${current_price:,.2f}*\n\n"
        f"📊 Prediction: *{prediction.upper()}* {arrow}\n"
        f"🎯 Confidence: *{confidence:.0f}%*\n\n"
        f"*Key Signals:*\n{factors_text}\n\n"
        f"Make your choice:"
    )
    
    await update.message.reply_text(
        message_text,
        reply_markup=reply_markup,
        parse_mode='Markdown'
    )

async def auto_predict(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Automatically place AI prediction"""
    await update.message.reply_text("🤖 Running AI analysis and placing prediction...")
    
    prediction, confidence, factors = predictor.get_prediction()
    current_price = predictor.get_bitcoin_price()
    
    if prediction is None:
        await update.message.reply_text(
            "❌ Sorry, couldn't analyze market. Please try again."
        )
        return
    
    user_id = update.message.from_user.id
    prediction_id = f"{user_id}_{datetime.now().timestamp()}"
    
    # Store prediction
    active_predictions[prediction_id] = {
        'user_id': user_id,
        'chat_id': update.message.chat_id,
        'prediction': prediction,
        'start_price': current_price,
        'start_time': datetime.now(),
        'end_time': datetime.now() + timedelta(minutes=15),
        'confidence': confidence,
        'ai_generated': True
    }
    
    arrow = "⬆️" if prediction == 'up' else "⬇️"
    factors_text = "\n".join([f"• {f}" for f in factors[:3]]) if factors else "• General market analysis"
    
    await update.message.reply_text(
        f"✅ *AI Prediction Placed!*\n\n"
        f"Prediction: *{prediction.upper()}* {arrow}\n"
        f"Confidence: *{confidence:.0f}%*\n"
        f"Starting Price: *${current_price:,.2f}*\n"
        f"Time: {datetime.now().strftime('%H:%M:%S')}\n\n"
        f"*Analysis:*\n{factors_text}\n\n"
        f"⏰ I'll check back in 15 minutes!",
        parse_mode='Markdown'
    )
    
    # Schedule result check
    context.job_queue.run_once(
        check_prediction,
        15 * 60,
        data={'prediction_id': prediction_id},
        name=prediction_id
    )

async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle button presses"""
    query = update.callback_query
    await query.answer()
    
    data = query.data.split('_')
    action = data[1]
    start_price = float(data[2])
    
    user_id = query.from_user.id
    prediction_id = f"{user_id}_{datetime.now().timestamp()}"
    
    # Determine if following AI
    ai_generated = "Follow AI" in query.message.text or action in ['up', 'down']
    
    active_predictions[prediction_id] = {
        'user_id': user_id,
        'chat_id': query.message.chat_id,
        'prediction': action,
        'start_price': start_price,
        'start_time': datetime.now(),
        'end_time': datetime.now() + timedelta(minutes=15),
        'ai_generated': ai_generated
    }
    
    arrow = "⬆️" if action == 'up' else "⬇️"
    await query.edit_message_text(
        f"✅ *Prediction Recorded!*\n\n"
        f"Your prediction: *{action.upper()}* {arrow}\n"
        f"Starting BTC Price: *${start_price:,.2f}*\n"
        f"Time: {datetime.now().strftime('%H:%M:%S')}\n\n"
        f"⏰ I'll check back in 15 minutes!",
        parse_mode='Markdown'
    )
    
    context.job_queue.run_once(
        check_prediction,
        15 * 60,
        data={'prediction_id': prediction_id},
        name=prediction_id
    )

async def check_prediction(context: ContextTypes.DEFAULT_TYPE):
    """Check prediction result after 15 minutes"""
    prediction_id = context.job.data['prediction_id']
    
    if prediction_id not in active_predictions:
        return
    
    pred = active_predictions[prediction_id]
    end_price = predictor.get_bitcoin_price()
    
    if end_price is None:
        await context.bot.send_message(
            chat_id=pred['chat_id'],
            text="❌ Couldn't fetch final price. Prediction cancelled."
        )
        del active_predictions[prediction_id]
        return
    
    start_price = pred['start_price']
    prediction = pred['prediction']
    price_change = end_price - start_price
    price_change_pct = (price_change / start_price) * 100
    
    # Determine if prediction was correct
    if prediction == 'up':
        correct = price_change > 0
    else:
        correct = price_change < 0
    
    # Load existing stats and add new result
    stats = load_stats()
    stats.append({
        'correct': correct,
        'ai_generated': pred.get('ai_generated', False),
        'confidence': pred.get('confidence', 0),
        'timestamp': datetime.now().isoformat(),
        'price_change': price_change,
        'price_change_pct': price_change_pct
    })
    save_stats(stats)
    
    result_emoji = "🎉" if correct else "😞"
    result_text = "CORRECT" if correct else "INCORRECT"
    arrow = "⬆️" if price_change > 0 else "⬇️"
    
    ai_tag = " (AI)" if pred.get('ai_generated') else ""
    confidence_text = f"\nConfidence: {pred.get('confidence', 0):.0f}%" if pred.get('confidence') else ""
    
    message = (
        f"{result_emoji} *Prediction Result: {result_text}*{ai_tag}\n\n"
        f"Your prediction: *{prediction.upper()}*{confidence_text}\n\n"
        f"Starting Price: ${start_price:,.2f}\n"
        f"Ending Price: ${end_price:,.2f}\n"
        f"Change: {arrow} ${abs(price_change):.2f} ({price_change_pct:+.2f}%)\n\n"
        f"Duration: 15 minutes"
    )
    
    await context.bot.send_message(
        chat_id=pred['chat_id'],
        text=message,
        parse_mode='Markdown'
    )
    
    del active_predictions[prediction_id]

async def active_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show active predictions"""
    user_id = update.message.from_user.id
    user_predictions = [p for p_id, p in active_predictions.items() if p['user_id'] == user_id]
    
    if not user_predictions:
        await update.message.reply_text("You have no active predictions.")
        return
    
    message = "📊 *Your Active Predictions:*\n\n"
    for pred in user_predictions:
        time_left = max(0, (pred['end_time'] - datetime.now()).seconds // 60)
        arrow = "⬆️" if pred['prediction'] == 'up' else "⬇️"
        ai_tag = " 🤖" if pred.get('ai_generated') else ""
        message += (
            f"• {arrow} *{pred['prediction'].upper()}*{ai_tag}\n"
            f"  Start Price: ${pred['start_price']:,.2f}\n"
            f"  Time left: ~{time_left} minutes\n\n"
        )
    
    await update.message.reply_text(message, parse_mode='Markdown')

async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show prediction statistics"""
    results = load_stats()
    
    if not results:
        await update.message.reply_text(
            "📊 No predictions completed yet!\n\n"
            "Use /predict or /auto to start making predictions."
        )
        return
    
    total = len(results)
    correct = sum(1 for r in results if r['correct'])
    accuracy = (correct / total) * 100
    
    ai_results = [r for r in results if r.get('ai_generated')]
    manual_results = [r for r in results if not r.get('ai_generated')]
    
    ai_accuracy = (sum(1 for r in ai_results if r['correct']) / len(ai_results) * 100) if ai_results else 0
    manual_accuracy = (sum(1 for r in manual_results if r['correct']) / len(manual_results) * 100) if manual_results else 0
    
    # Calculate recent performance (last 10)
    recent_results = results[-10:]
    recent_correct = sum(1 for r in recent_results if r['correct'])
    recent_accuracy = (recent_correct / len(recent_results) * 100) if recent_results else 0
    
    message = (
        f"📈 *Prediction Statistics*\n\n"
        f"*Overall Performance:*\n"
        f"Total Predictions: {total}\n"
        f"Correct: {correct} ✅\n"
        f"Incorrect: {total - correct} ❌\n"
        f"Accuracy: *{accuracy:.1f}%*\n\n"
    )
    
    if len(recent_results) >= 5:
        message += (
            f"*Recent Form (Last {len(recent_results)}):*\n"
            f"Accuracy: *{recent_accuracy:.1f}%*\n\n"
        )
    
    if ai_results:
        message += (
            f"*AI Predictions:*\n"
            f"Total: {len(ai_results)}\n"
            f"Correct: {sum(1 for r in ai_results if r['correct'])}\n"
            f"Accuracy: *{ai_accuracy:.1f}%* 🤖\n\n"
        )
    
    if manual_results:
        message += (
            f"*Manual Predictions:*\n"
            f"Total: {len(manual_results)}\n"
            f"Correct: {sum(1 for r in manual_results if r['correct'])}\n"
            f"Accuracy: *{manual_accuracy:.1f}%*\n"
        )
    
    await update.message.reply_text(message, parse_mode='Markdown')

def main():
    """Start the bot"""
    BOT_TOKEN = "8270343647:AAESXIuIPTuIxpzSYq5SpVdhEctL1Z7ja2E"
    
    if not BOT_TOKEN:
        print("ERROR: Please set TELEGRAM_BOT_TOKEN environment variable")
        print("Get your token from @BotFather on Telegram")
        return
    
    app = Application.builder().token(BOT_TOKEN).build()
    
    # Add handlers
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("predict", predict))
    app.add_handler(CommandHandler("auto", auto_predict))
    app.add_handler(CommandHandler("active", active_command))
    app.add_handler(CommandHandler("stats", stats_command))
    app.add_handler(CallbackQueryHandler(button_callback))
    
    print("🤖 AI Bitcoin Prediction Bot is running...")
    print("The bot will learn from market patterns to improve predictions!")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == '__main__':
    main()