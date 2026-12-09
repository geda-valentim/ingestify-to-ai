from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status, Form, Request
from shared.i18n import api_error
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from datetime import timedelta

from shared.database import get_db
from shared.models import User
from shared.schemas import SetupStatus, UserCreate, UserLogin, UserResponse, Token
from fastapi.security import HTTPAuthorizationCredentials
from shared.auth import (
    hash_password,
    authenticate_user,
    bearer_scheme,
    create_access_token,
    verify_token,
)
from shared.config import get_settings
from shared import rate_limit, root
from api.iam_deps import authenticated, platform_view, request_decider, request_principal
from shared.iam.decide import Decider
from shared.engines import user_limits
from api.admin_users_routes import RemoteSpend

settings = get_settings()
router = APIRouter()


@router.post("/register", summary="Registrar usuário", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def register(
    user_data: UserCreate,
    request: Request,
    db: Session = Depends(get_db),
    background: BackgroundTasks = None,
):
    """
    Register a new user

    ## Request Body:
    ```json
    {
      "email": "user@example.com",
      "username": "testuser",
      "password": "Test123"
    }
    ```

    ## Returns:
    User object with id, email, username, is_active, created_at, is_admin

    The first account of an installation without root becomes its root user
    (spec 0019); see GET /auth/setup. `setup_token` is only read for that account.

    ## Errors:
    - 400: Email or username already exists
    - 403: ROOT_SETUP_TOKEN_REQUIRED / ROOT_SETUP_TOKEN_INVALID (root account only)
    - 429: Too many registrations from this IP
    """
    rate_limit.hit("register:ip", rate_limit.client_ip(request), settings.register_limit_per_hour, 3600)

    # Check if email already exists
    existing_email = db.query(User).filter(User.email == user_data.email).first()
    if existing_email:
        raise api_error(status.HTTP_400_BAD_REQUEST, "EMAIL_ALREADY_REGISTERED")

    # Check if username already exists
    existing_username = db.query(User).filter(User.username == user_data.username).first()
    if existing_username:
        raise api_error(status.HTTP_400_BAD_REQUEST, "USERNAME_TAKEN")

    # Create new user - as the installation's root when there is none yet (spec 0019)
    hashed_pw = hash_password(user_data.password)
    new_user = User(
        email=user_data.email,
        username=user_data.username,
        hashed_password=hashed_pw,
        is_active=True,
    )
    try:
        new_user = root.create_user(
            db, new_user, setup_token=user_data.setup_token, ip=rate_limit.client_ip(request)
        )
    except root.RootError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.message})
    except IntegrityError:
        # A concurrent registration took the same email or username after the checks above
        db.rollback()
        raise api_error(status.HTTP_400_BAD_REQUEST, "EMAIL_OR_USERNAME_EXISTS")

    if new_user.is_root and background is not None:
        # Spec 0020: the new root creates the default execution profiles. Seeding takes
        # the authorization epoch lock, so it runs after the response, off the event
        # loop (Starlette runs sync background tasks in the threadpool); best effort.
        from shared.access.seed import seed_if_root

        background.add_task(seed_if_root, sessionmaker(bind=db.get_bind()), "root created")
    return UserResponse.for_user(new_user)


@router.get("/setup", response_model=SetupStatus, summary="Estado da instalação (root pendente)")
def setup_status(db: Session = Depends(get_db)):
    """
    Whether this installation still needs its root user (spec 0019).

    `root_pending` is true only for a brand-new installation (no users): the next
    registration becomes root. An installation with users but no root keeps plain
    registrations; an operator designates root with `make_admin.py --root`.
    Public on purpose: the registration screen uses it to explain that the account
    becomes root and whether a setup token is needed. Reveals nothing else.
    """
    return SetupStatus(
        root_exists=root.root_exists(db),
        root_pending=root.root_pending(db),
        setup_token_required=root.setup_token_required(),
    )


def _lockout_identity(db: Session, login: str) -> str:
    """
    Stable key for the per-account failure counter.

    Login accepts a username or an email; both map to the same user ID so an
    attacker cannot get two failure budgets by alternating them. Unknown names
    fall back to the normalized string (still rate limited, no enumeration).
    """
    normalized = rate_limit.normalize_identity(login)
    user = db.query(User).filter(
        or_(func.lower(User.username) == normalized, func.lower(User.email) == normalized)
    ).first()
    return f"user:{user.id}" if user else f"name:{normalized}"


@router.post("/login", summary="Fazer login", response_model=Token)
async def login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db)
):
    """
    Login with username/email and password (OAuth2 compatible)

    ## Request Body (form-urlencoded):
    - username: testuser (or email)
    - password: Test123

    ## Returns:
    ```json
    {
      "access_token": "eyJ...",
      "token_type": "bearer"
    }
    ```

    ## Usage:
    Use the access_token in subsequent requests:
    ```
    Authorization: Bearer eyJ...
    ```

    ## Errors:
    - 401: Invalid credentials
    - 429: Too many attempts (per IP, or too many failures for this account)
    """
    account = _lockout_identity(db, username)
    rate_limit.hit("login:ip", rate_limit.client_ip(request), settings.rate_limit_per_minute, 60)
    rate_limit.check_failures("login:failed", account, settings.login_max_failed_attempts)

    user = authenticate_user(db, username, password)

    if not user:
        rate_limit.record_failure("login:failed", account, settings.login_lockout_seconds)
        raise api_error(status.HTTP_401_UNAUTHORIZED, "INVALID_CREDENTIALS",
                        headers={"WWW-Authenticate": "Bearer"})

    if not user.is_active:
        raise api_error(status.HTTP_400_BAD_REQUEST, "USER_INACTIVE")

    rate_limit.reset("login:failed", account)

    # Create access token
    access_token_expires = timedelta(minutes=settings.jwt_expiration_minutes)
    access_token = create_access_token(
        data={"sub": user.id},
        expires_delta=access_token_expires
    )

    return {
        "access_token": access_token,
        "token_type": "bearer"
    }


@router.post("/refresh", summary="Renovar token JWT", response_model=Token)
async def refresh_token(
    bearer: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: Session = Depends(get_db),
):
    """
    Troca um JWT ainda válido por um novo, com validade renovada.

    É o "heartbeat" do frontend: enquanto a pessoa usa o app, a sessão é
    renovada antes de expirar; parada por mais que `JWT_EXPIRATION_MINUTES`,
    ela expira e o login é pedido de novo.

    Só aceita `Authorization: Bearer <jwt>`. Uma API key não vira sessão.

    ## Erros:
    - 401: token ausente, expirado ou inválido, ou usuário inativo
    """
    unauthorized = api_error(status.HTTP_401_UNAUTHORIZED, "SESSION_INVALID",
                             headers={"WWW-Authenticate": "Bearer"})
    user_id = verify_token(bearer.credentials) if bearer else None
    if not user_id:
        raise unauthorized

    user = db.query(User).filter(User.id == user_id).first()
    if user is None or not user.is_active:
        raise unauthorized

    access_token = create_access_token(
        data={"sub": user.id},
        expires_delta=timedelta(minutes=settings.jwt_expiration_minutes),
    )
    return {"access_token": access_token, "token_type": "bearer"}


@router.get("/me", summary="Usuário autenticado", response_model=UserResponse)
def get_current_user_info(
    request: Request,
    current_user: User = Depends(authenticated()),
    db: Session = Depends(get_db),
    decider: Decider = Depends(request_decider),
):
    """
    Get information about the currently authenticated user

    ## Headers Required:
    ```
    Authorization: Bearer <token>
    ```
    or
    ```
    X-API-Key: <api_key>
    ```

    ## Returns:
    User object with id, email, username, is_active, created_at, is_admin, and:
    - `permissions`: flat list, the 0009 engine permissions plus the platform/IAM
      permissions the caller holds under the current IAM_MODE (spec 0014 CA12)
    - `bootstrap`: emergency access (the is_admin column or ADMIN_USER_IDS)
    - `platform_roles`: managed roles held through active bindings

    ## Errors:
    - 401: Not authenticated or invalid token/API key
    """
    from shared.access.policy import navigation

    # Plain `def` (threadpool): navigation and the bindings lookup are blocking DB I/O.
    access = navigation(db, current_user)
    platform = platform_view(decider, request_principal(request, current_user))
    return UserResponse.for_user(current_user).model_copy(
        update={
            "permissions": sorted(set(access["permissions"]) | platform.permissions),
            "engine_access_enabled": access["enabled"],
            "bootstrap": platform.bootstrap,
            "platform_roles": list(platform.roles),
        }
    )


@router.get("/me/remote-spend", summary="Meu gasto remoto no período", response_model=RemoteSpend)
def get_my_remote_spend(
    current_user: User = Depends(authenticated()),
    db: Session = Depends(get_db),
):
    """
    O gasto do próprio usuário em engines remotas (pagas) no período de orçamento atual e o teto que vale
    para ele em cada funcionalidade com engine remota. Mesmo formato de
    `GET /admin/users/{user_id}/remote-spend`; só lê os dados de quem chama.

    - `committed_usd` = `settled_usd` (liquidado) + `reserved_usd` (reservado em andamento): é o valor
      comparado com o teto antes de cada execução remota.
    - `committed_weighted_usd`: a mesma soma com cada execução multiplicada pelo `cap_weight` do seu nível de
      serviço (`priority` pesa 2 por padrão). Com os níveis de serviço ligados, é este o valor comparado com o
      teto.
    - `features[].limit_usd`: o teto efetivo (`override_usd` definido por um admin, senão o
      `user_period_limit_usd` da rota; `null` = sem teto por usuário; `0` = não roda remoto).
    - O período é o da engine remota (dia de corte e fuso dela); com corte no dia 1, o mês do calendário.
    """
    return user_limits.view(db, current_user)
