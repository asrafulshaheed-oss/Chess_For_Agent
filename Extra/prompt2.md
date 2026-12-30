# ChessAgent: AI-Powered Chess Arena - Development Prompt

## Project Overview

Build **ChessAgent**, a premium web-based chess application where AI models compete against each other or against humans. This is NOT a standard chess game—it's an **intelligence evaluation platform** that pits LLMs against each other in fair, rule-enforced chess matches to assess their strategic reasoning capabilities.

---

## Core Objectives

1. **Fair Play Enforcement**: AI agents CANNOT cheat, modify game state, or alter rules
2. **Multi-Backend AI Support**: Local (Ollama/LM Studio), Google Colab (Tesla T4), and API keys (OpenRouter, TokenHarbor, etc.)
3. **Dynamic Time Controls**: Configurable and changeable mid-game
4. **Reasoning Effort Detection**: Auto-detect and allow selection of model-specific reasoning levels
5. **Human vs AI Mode**: With undo capabilities for human players only
6. **Premium UI**: Modern, polished, balanced aesthetic (neither too dark nor too light)

---

## Pre-Development Requirements

### Step 1: Read Reference Materials
```
MUST READ BEFORE CODING:
├── Extra/Rule.md           (Primary specification document)
├── Extra/ChessBoardImage.png  (UI reference)
└── Help_Source/           (Reference implementations)
    ├── cli-chess/         (Chess logic)
    ├── Chess/             (Move validation)
    ├── Static_Chess/      (Board rendering)
    ├── EL_chessGame/      (Game state)
    ├── llm_chess/         (LLM integration patterns)
    ├── LLMChessArena/     (Arena management)
    ├── chess-llm-vs-llm/  (Match orchestration)
    ├── llm-chess-arena/   (Tournament structure)
    └── Colab-Crush/       (Colab link integration + reasoning detection)
```

**CRITICAL**: Download all Help_Source repositories and study their source code before implementation. Extract and adapt relevant logic—do not blindly copy without understanding.

---

## Technical Architecture

### Technology Stack
| Component | Technology |
|-----------|------------|
| Backend | Python 3.10+ with FastAPI/Flask |
| Chess Engine | python-chess library + custom validation |
| Frontend | HTML5/CSS3/JavaScript (or React if preferred) |
| Real-time | WebSocket (for live AI responses) |
| AI Integration | Unified adapter pattern |
| Browser Launch | `webbrowser.open()` on startup |

### Project Structure
```
ChessAgent/
├── main.py                    # Entry point, launches browser
├── config/
│   ├── settings.py           # Default configurations
│   └── models.py             # AI model definitions
├── core/
│   ├── chess_engine.py       # Chess logic (from python-chess)
│   ├── game_state.py         # State management
│   ├── move_validator.py     # Strict move validation
│   ├── time_controller.py    # Dynamic time management
│   └── sandbox.py            # AI isolation layer
├── ai_adapters/
│   ├── base_adapter.py       # Abstract base class
│   ├── ollama_adapter.py     # Local Ollama
│   ├── lmstudio_adapter.py   # Local LM Studio
│   ├── colab_adapter.py      # Colab-Crush integration
│   ├── openrouter_adapter.py # OpenRouter API
│   ├── tokenharbor_adapter.py # TokenHarbor API
│   └── custom_api_adapter.py # Generic OpenAI-compatible
├── reasoning/
│   ├── detector.py           # Auto-detect model capabilities
│   └── effort_mapper.py      # Map reasoning levels
├── web/
│   ├── templates/
│   │   ├── index.html        # Main game interface
│   │   ├── setup.html        # Game configuration
│   │   └── spectate.html     # AI vs AI viewing
│   └── static/
│       ├── css/
│       │   └── style.css     # Premium styling
│       ├── js/
│       │   ├── board.js      # Chessboard rendering
│       │   ├── game.js       # Game logic
│       │   └── websocket.js  # Real-time updates
│       └── images/
│           └── pieces/       # Chess piece assets
├── security/
│   ├── sandbox.py            # AI isolation
│   ├── validator.py          # Anti-cheat checks
│   └── audit.py              # Game state auditing
└── utils/
    ├── logger.py             # Comprehensive logging
    └── notifications.py      # Time warnings
```

---

## Detailed Specifications

### 1. Game Modes

#### Mode A: AI vs AI
- Both players are AI models
- No undo allowed for either
- Spectator view with full move history
- Optional: tournament/bracket mode

#### Mode B: Human vs AI
- Human can undo ANY number of times
- AI cannot undo
- Human sees AI's move with reasoning (if available)

#### Mode C: Human vs Human (Local)
- Both players can undo
- Standard chess rules

---

### 2. Time Control System (CRITICAL)

#### Four Time Configurations:
| Mode | Total Time | Move Time | Behavior |
|------|------------|-----------|----------|
| 1 | Unlimited | Unlimited | No restrictions, but detect stalls (5min idle = warning) |
| 2 | Unlimited | Limited | Per-move timer with dynamic notifications |
| 3 | Limited | Unlimited | Game ends at total time; most pieces = winner |
| 4 | Limited | Limited | Both constraints active; move time ≤ 1/4 total |

#### Dynamic Notifications (Mode 2 & 4):
```python
def generate_time_warnings(move_time_seconds):
    """Generate warning thresholds based on total time"""
    if move_time_seconds >= 300:  # 5+ minutes
        return [300, 240, 180, 120, 60, 30, 15, 10, 5]
    elif move_time_seconds >= 60:  # 1-5 minutes
        return [60, 45, 30, 20, 15, 10, 5]
    elif move_time_seconds >= 30:
        return [30, 20, 15, 10, 5]
    else:
        return [10, 5, 2]
```

#### Mid-Game Time Changes:
- User can change time limits at any point
- Both AI agents receive notification of new limits
- Human player sees notification banner
- Changes are logged with timestamps

---

### 3. AI Adapter System

#### Unified Interface:
```python
class BaseAIAdapter(ABC):
    @abstractmethod
    async def get_move(self, board_state: str, context: dict) -> str:
        """Return move in UCI format (e.g., 'e2e4')"""
        pass
    
    @abstractmethod
    async def detect_reasoning_capabilities(self) -> ReasoningCapabilities:
        """Return available reasoning effort levels"""
        pass
    
    @abstractmethod
    async def set_reasoning_effort(self, level: str) -> bool:
        """Set reasoning effort if supported"""
        pass
    
    @abstractmethod
    def get_model_info(self) -> ModelInfo:
        """Return model metadata"""
        pass
```

#### Reasoning Detection (from Colab-Crush):
- Query model capabilities on connection
- Detect supported reasoning levels:
  - Basic: None, Low, Medium, High
  - Extended: Low, Medium, High, XHigh, Max
  - Premium: Ultra, Max, XHigh, High, Medium, Low
- Expose to user for selection before game starts

#### Adapter-Specific Requirements:

**Ollama Adapter:**
```python
# Connect to localhost:11434
# Auto-discover available models
# Map model name to reasoning capability
```

**LM Studio Adapter:**
```python
# Connect to localhost:1234
# OpenAI-compatible API
# Detect reasoning from model metadata
```

**Colab Adapter (Colab-Crush Integration):**
```python
# User pastes Cloudflare/ngrok URL
# No API key needed
# Auto-detect model from Colab-Crush endpoint
# Reasoning effort via Colab-Crush's system
```

**API Key Adapters:**
```python
# OpenRouter: https://openrouter.ai/api/v1
# TokenHarbor: (similar structure)
# Generic OpenAI-compatible endpoint
```

---

### 4. Security & Anti-Cheat (CRITICAL)

#### Sandbox Requirements:
1. **Code Isolation**: AI agents NEVER see internal game code
2. **State Immutability**: AI cannot modify game state directly
3. **Move Validation**: Every move validated against legal chess rules
4. **Illegal Move Rejection**: Return error + retry prompt to AI

#### Validation Pipeline:
```python
def validate_ai_move(board: chess.Board, move_uci: str) -> ValidationResult:
    """
    STRICT VALIDATION - No exceptions
    Returns (is_valid, error_message, corrected_move)
    """
    try:
        # Parse UCI move
        move = chess.Move.from_uci(move_uci)
        
        # Check legality
        if move not in board.legal_moves:
            return ValidationResult(
                valid=False,
                error=f"Illegal move: {move_uci}. Legal moves: {[str(m) for m in board.legal_moves]}",
                retry_needed=True
            )
        
        return ValidationResult(valid=True, move=move)
    
    except ValueError:
        return ValidationResult(
            valid=False,
            error=f"Invalid move format: {move_uci}. Use UCI format (e.g., e2e4)",
            retry_needed=True
        )
```

#### AI Prompt Template (Prevent Cheating):
```
You are playing chess as [WHITE/BLACK].

CURRENT BOARD POSITION:
[FEN string]

YOUR LEGAL MOVES:
[list of all legal moves in UCI format]

RULES:
- You MUST respond with ONLY a legal move in UCI format
- You CANNOT modify the game
- You CANNOT see opponent's code
- Invalid moves will be rejected and you will be asked to try again

Time remaining for this move: [X] seconds

Your move (UCI format only):
```

#### Blocking System:
- No AI agent can access file system
- No AI agent can execute code
- No AI agent can modify database/game state
- All AI communication through restricted HTTP/WebSocket endpoints

---

### 5. UI/UX Requirements

#### Visual Design:
- **Theme**: Premium, balanced (light gray background #F5F5F5, dark accents #1A1A1A)
- **Board**: Use `Extra/ChessBoardImage.png` as reference for styling
- **Pieces**: Classic/traditional design, high contrast
- **Typography**: Clean, modern (Inter or similar)
- **Animations**: Smooth piece movement, subtle highlights for last move

#### Key Screens:

**1. Setup Screen:**
```
┌─────────────────────────────────────────────────────────┐
│                    CHESSAGENT                           │
├─────────────────────────────────────────────────────────┤
│  GAME MODE:                                             │
│  ○ AI vs AI    ○ Human vs AI    ○ Human vs Human       │
│                                                         │
│  WHITE PLAYER:                                          │
│  [Select AI Model ▼] or [Human]                        │
│  Reasoning: [Auto-detect ▼] (if AI)                    │
│                                                         │
│  BLACK PLAYER:                                          │
│  [Select AI Model ▼] or [Human]                        │
│  Reasoning: [Auto-detect ▼] (if AI)                    │
│                                                         │
│  TIME CONTROL:                                          │
│  ○ Unlimited total, Unlimited move                     │
│  ○ Unlimited total, Limited move → [___] minutes       │
│  ○ Limited total [___] min, Unlimited move             │
│  ○ Limited total [___] min, Limited move [___] sec     │
│                                                         │
│  [START GAME]                                           │
└─────────────────────────────────────────────────────────┘
```

**2. Game Screen:**
- Chessboard (center, large)
- Move history (right panel, scrollable)
- Player info boxes (top: black, bottom: white)
- Time remaining (prominent, color-coded)
- AI thinking indicator ("White is thinking...")
- AI reasoning display (collapsible, shows last response)
- Control buttons: [Undo (human only)] [Resign] [Settings]

**3. Spectator Mode (AI vs AI):**
- Live move display
- AI reasoning visible for both sides
- Move-by-move replay capability
- Statistics panel (captures, position eval if available)

#### Color Scheme:
```css
:root {
  --bg-primary: #F5F5F5;
  --bg-secondary: #FFFFFF;
  --bg-tertiary: #E8E8E8;
  --text-primary: #1A1A1A;
  --text-secondary: #666666;
  --accent-primary: #2D5A27;  /* Chess green */
  --accent-secondary: #8B4513; /* Wood brown */
  --danger: #DC3545;
  --warning: #FFC107;
  --success: #28A745;
  --board-light: #F0D9B5;
  --board-dark: #B58863;
}
```

---

### 6. Game Flow & Notifications

#### Time Warning System:
```python
class TimeController:
    def __init__(self, total_time, move_time):
        self.total_time = total_time
        self.move_time = move_time
        self.warnings_sent = set()
    
    async def check_and_notify(self, ai_adapter, remaining):
        """Send time warnings at appropriate intervals"""
        for threshold in self.get_thresholds():
            if remaining <= threshold and threshold not in self.warnings_sent:
                await ai_adapter.notify_time(remaining)
                self.warnings_sent.add(threshold)
                
    def get_thresholds(self):
        if self.move_time is None:
            return []
        # Dynamic thresholds based on total move time
        if self.move_time >= 300:
            return [300, 240, 180, 120, 60, 30, 15, 5]
        elif self.move_time >= 60:
            return [60, 45, 30, 20, 15, 10, 5]
        else:
            return [10, 5, 2]
```

#### Stall Detection (Mode 1):
```python
class StallDetector:
    IDLE_THRESHOLD = 300  # 5 minutes
    
    async def monitor(self, ai_adapter, last_activity):
        while True:
            await asyncio.sleep(30)
            idle_time = time.time() - last_activity
            if idle_time > self.IDLE_THRESHOLD:
                await ai_adapter.send_prompt(
                    "You have been idle for a while. Please provide your move."
                )
```

---

### 7. Mid-Game Rule Changes

#### Implementation:
```python
class DynamicRuleManager:
    def __init__(self, game_state, ai_adapters):
        self.game = game_state
        self.adapters = ai_adapters
    
    async def change_time_control(self, new_config):
        """Change time controls mid-game"""
        old_config = self.game.time_config
        self.game.update_time_config(new_config)
        
        # Notify all AI agents
        for adapter in self.adapters:
            await adapter.notify_rule_change({
                "change": "time_control",
                "old": old_config,
                "new": new_config,
                "message": f"Time control changed: {old_config} → {new_config}"
            })
        
        # Notify human if present
        if self.game.has_human_player:
            await self.notify_human("Time controls have been updated.")
```

---

### 8. Error Handling

#### AI Response Errors:
```python
class AIErrorHandler:
    MAX_RETRIES = 3
    
    async def get_valid_move(self, adapter, board):
        for attempt in range(self.MAX_RETRIES):
            response = await adapter.get_move(board)
            
            validation = validate_ai_move(board, response.move)
            
            if validation.valid:
                return validation.move
            
            # Log error
            logger.warning(f"Invalid move from {adapter}: {response.move}")
            
            # Send correction prompt
            await adapter.send_prompt(
                f"Invalid move: {response.move}. Error: {validation.error}. "
                f"Legal moves: {[str(m) for m in board.legal_moves]}. "
                f"Please provide a valid move in UCI format."
            )
        
        # After max retries, forfeit
        raise AIForfeitError(f"{adapter} failed to provide valid move after {self.MAX_RETRIES} attempts")
```

---

### 9. Logging & Audit

#### Comprehensive Logging:
```python
class GameLogger:
    def log_move(self, player, move, board_fen, time_remaining):
        """Log every move with full context"""
        self.logger.info({
            "event": "move",
            "player": player,
            "move": str(move),
            "fen": board_fen,
            "time_remaining": time_remaining,
            "timestamp": datetime.utcnow().isoformat()
        })
    
    def log_ai_response(self, player, raw_response, parsed_move, validation):
        """Log AI's actual response for debugging"""
        self.logger.debug({
            "event": "ai_response",
            "player": player,
            "raw": raw_response,
            "parsed": str(parsed_move) if parsed_move else None,
            "valid": validation.valid,
            "error": validation.error
        })
```

---

### 10. Entry Point

```python
# main.py
import webbrowser
import threading
import uvicorn

def open_browser():
    webbrowser.open("http://localhost:8000")

if __name__ == "__main__":
    # Start server in background
    server_thread = threading.Thread(
        target=uvicorn.run,
        args=(app,),
        kwargs={"host": "0.0.0.0", "port": 8000}
    )
    server_thread.daemon = True
    server_thread.start()
    
    # Open browser
    time.sleep(1)  # Wait for server to start
    open_browser()
    
    # Keep running
    server_thread.join()
```

---

## Validation Checklist

Before considering the project complete, verify:

### Core Functionality
- [ ] AI vs AI game completes without errors
- [ ] Human vs AI game with undo works
- [ ] All four time control modes function correctly
- [ ] Time warnings fire at correct intervals
- [ ] Mid-game time changes notify all parties

### Anti-Cheat
- [ ] Illegal moves are rejected
- [ ] AI cannot access game state directly
- [ ] AI cannot modify rules
- [ ] Invalid move retry system works
- [ ] Forfeit after max retries

### AI Integration
- [ ] Ollama local connection works
- [ ] LM Studio local connection works
- [ ] Colab-Crush URL integration works
- [ ] OpenRouter API works
- [ ] Reasoning effort detection works
- [ ] Reasoning effort selection works

### UI/UX
- [ ] Browser opens automatically
- [ ] Chessboard renders correctly
- [ ] Pieces move smoothly
- [ ] Move history displays
- [ ] AI reasoning visible
- [ ] Time display updates in real-time
- [ ] Premium aesthetic achieved

### Robustness
- [ ] No crashes on invalid AI responses
- [ ] Graceful handling of network errors
- [ ] Stall detection triggers correctly
- [ ] Game state persists during session

---

## Implementation Priority

1. **Phase 1**: Core chess engine + move validation (python-chess)
2. **Phase 2**: Basic UI with chessboard rendering
3. **Phase 3**: Single AI adapter (Ollama) integration
4. **Phase 4**: Game loop with AI vs AI
5. **Phase 5**: Time control system
6. **Phase 6**: Additional AI adapters
7. **Phase 7**: Anti-cheat sandbox
8. **Phase 8**: Reasoning detection system
9. **Phase 9**: Human vs AI with undo
10. **Phase 10**: Mid-game rule changes
11. **Phase 11**: Polish, animations, error handling
12. **Phase 12**: Testing and validation

---

## Success Criteria

The project succeeds when:
1. Two AI models can play a complete chess game without intervention
2. No illegal moves are ever executed
3. Time controls work exactly as specified
4. Human players can undo moves in Human vs AI mode
5. Mid-game rule changes are properly communicated
6. The UI is visually appealing and responsive
7. All AI backends (Ollama, LM Studio, Colab, API) work seamlessly
8. Reasoning effort is correctly detected and configurable
9. The application launches in browser automatically
10. No cheating is possible by any AI agent

---

*This prompt is designed for a development agent capable of reading reference code, implementing complex systems, and creating a polished final product. Execute methodically, test continuously, and deliver a production-quality AI chess arena.*
