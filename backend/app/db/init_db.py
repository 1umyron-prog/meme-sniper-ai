from backend.app.db.database import Base, engine
from backend.app.models.attention_snapshot import AttentionSnapshot
from backend.app.models.candidate_signal import CandidateSignal
from backend.app.models.pair import Pair
from backend.app.models.social_snapshot import SocialSnapshot
from backend.app.models.token import Token
from backend.app.models.token_profile import TokenProfile


def init_db() -> None:
    Base.metadata.create_all(bind=engine)