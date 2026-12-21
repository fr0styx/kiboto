"""The words of the sign-in pages apps send people to (/sso), in the five languages Kiboto speaks.

The pages are drawn by the server before Kiboto's own page has loaded, like the app gate's, so their
words live here; German speaks to people as "Sie", Chinese as 你.
"""

from __future__ import annotations

from typing import Any

LANGS = ("en", "de", "es", "fr", "zh")

WORDS: dict[str, dict[str, str]] = {
    "title": {
        "en": "Sign in to {app}",
        "de": "Bei {app} anmelden",
        "es": "Iniciar sesión en {app}",
        "fr": "Se connecter à {app}",
        "zh": "登录 {app}",
    },
    "continue_as": {
        "en": "Continue as {name}?",
        "de": "Als {name} fortfahren?",
        "es": "¿Continuar como {name}?",
        "fr": "Continuer en tant que {name} ?",
        "zh": "以 {name} 的身份继续？",
    },
    "told": {
        "en": "{app} is told your name and that you are {role} in this household.",
        "de": "{app} erfährt Ihren Namen und dass Sie in diesem Haushalt {role} sind.",
        "es": "{app} recibe tu nombre y que eres {role} en este hogar.",
        "fr": "{app} reçoit votre nom et le fait que vous êtes {role} dans ce foyer.",
        "zh": "{app} 会知道你的名字，以及你在这个家里是{role}。",
    },
    "told_email": {
        "en": "It is also told your e-mail address, {email}.",
        "de": "Außerdem erfährt es Ihre E-Mail-Adresse, {email}.",
        "es": "También recibe tu dirección de correo, {email}.",
        "fr": "Elle reçoit aussi votre adresse e-mail, {email}.",
        "zh": "它还会知道你的电子邮件地址 {email}。",
    },
    "continue": {"en": "Continue", "de": "Fortfahren", "es": "Continuar", "fr": "Continuer", "zh": "继续"},
    "not_you": {
        "en": "Not you? Sign in as someone else",
        "de": "Nicht Sie? Als jemand anderes anmelden",
        "es": "¿No eres tú? Inicia sesión como otra persona",
        "fr": "Ce n'est pas vous ? Connectez-vous avec un autre compte",
        "zh": "不是你？以其他人身份登录",
    },
    "sending": {
        "en": "Signing you in…",
        "de": "Sie werden angemeldet …",
        "es": "Iniciando sesión…",
        "fr": "Connexion en cours…",
        "zh": "正在登录…",
    },
    "no_key": {
        "en": "This page can't confirm it's you. Open Kiboto, sign in again, then start again from the app.",
        "de": "Diese Seite kann nicht bestätigen, dass Sie es sind. Öffnen Sie Kiboto, melden Sie sich erneut an und starten Sie dann noch einmal in der App.",
        "es": "Esta página no puede confirmar que eres tú. Abre Kiboto, vuelve a iniciar sesión y empieza de nuevo desde la app.",
        "fr": "Cette page ne peut pas confirmer qu'il s'agit de vous. Ouvrez Kiboto, reconnectez-vous, puis recommencez depuis l'application.",
        "zh": "此页面无法确认是你本人。请打开 Kiboto 重新登录，然后从应用重新开始。",
    },
    "failed": {
        "en": "That didn't work. Go back to the app and start again.",
        "de": "Das hat nicht geklappt. Gehen Sie zurück zur App und starten Sie noch einmal.",
        "es": "No ha funcionado. Vuelve a la app y empieza de nuevo.",
        "fr": "Cela n'a pas fonctionné. Revenez à l'application et recommencez.",
        "zh": "没有成功。请回到应用重新开始。",
    },
    "fresh": {
        "en": "{app} asks you to sign in to Kiboto again first.",
        "de": "{app} bittet Sie, sich zuerst erneut bei Kiboto anzumelden.",
        "es": "{app} te pide que vuelvas a iniciar sesión en Kiboto primero.",
        "fr": "{app} vous demande d'abord de vous reconnecter à Kiboto.",
        "zh": "{app} 要求你先重新登录 Kiboto。",
    },
    "sign_in_again": {
        "en": "Sign in again",
        "de": "Erneut anmelden",
        "es": "Volver a iniciar sesión",
        "fr": "Se reconnecter",
        "zh": "重新登录",
    },
    "locked": {
        "en": "Kiboto is locked on this device. Unlock it, then start again from the app.",
        "de": "Kiboto ist auf diesem Gerät gesperrt. Entsperren Sie es und starten Sie dann noch einmal in der App.",
        "es": "Kiboto está bloqueado en este dispositivo. Desbloquéalo y empieza de nuevo desde la app.",
        "fr": "Kiboto est verrouillé sur cet appareil. Déverrouillez-le, puis recommencez depuis l'application.",
        "zh": "Kiboto 在此设备上已锁定。请先解锁，然后从应用重新开始。",
    },
    "refused_title": {
        "en": "You can't sign in to {app}",
        "de": "Sie können sich nicht bei {app} anmelden",
        "es": "No puedes iniciar sesión en {app}",
        "fr": "Vous ne pouvez pas vous connecter à {app}",
        "zh": "你无法登录 {app}",
    },
    "why_not_shared": {
        "en": "Ask an administrator to share {app} with you.",
        "de": "Bitten Sie eine Administratorin oder einen Administrator, {app} für Sie freizugeben.",
        "es": "Pide a un administrador que comparta {app} contigo.",
        "fr": "Demandez à un administrateur de partager {app} avec vous.",
        "zh": "请让管理员与你共享 {app}。",
    },
    "why_hours": {
        "en": "It's outside your sign-in hours.",
        "de": "Es ist außerhalb Ihrer Anmeldezeiten.",
        "es": "Estás fuera de tu horario de inicio de sesión.",
        "fr": "Vous êtes en dehors de vos heures de connexion.",
        "zh": "现在不在你的登录时间内。",
    },
    "why_disabled": {
        "en": "This account is turned off.",
        "de": "Dieses Konto ist ausgeschaltet.",
        "es": "Esta cuenta está desactivada.",
        "fr": "Ce compte est désactivé.",
        "zh": "此账户已停用。",
    },
    "why_helper": {
        "en": "Helper accounts can't sign in to apps.",
        "de": "Helfer-Konten können sich nicht bei Apps anmelden.",
        "es": "Las cuentas de ayuda no pueden iniciar sesión en apps.",
        "fr": "Les comptes d'aide ne peuvent pas se connecter aux applications.",
        "zh": "协助者账户不能登录应用。",
    },
    "why_password": {
        "en": "Change your Kiboto password first, then start again from the app.",
        "de": "Ändern Sie zuerst Ihr Kiboto-Passwort und starten Sie dann noch einmal in der App.",
        "es": "Cambia primero tu contraseña de Kiboto y empieza de nuevo desde la app.",
        "fr": "Changez d'abord votre mot de passe Kiboto, puis recommencez depuis l'application.",
        "zh": "请先修改你的 Kiboto 密码，然后从应用重新开始。",
    },
    "why_role": {
        "en": "{app} is not open to accounts like yours through Kiboto.",
        "de": "{app} ist über Kiboto nicht für Konten wie Ihres geöffnet.",
        "es": "{app} no está abierta a cuentas como la tuya a través de Kiboto.",
        "fr": "{app} n'est pas ouverte aux comptes comme le vôtre via Kiboto.",
        "zh": "通过 Kiboto，{app} 不对你这类账户开放。",
    },
    "why_two_step": {
        "en": "Turn on two-step sign-in in Kiboto first, then start again from the app.",
        "de": "Schalten Sie zuerst die Anmeldung in zwei Schritten in Kiboto ein und starten Sie dann noch einmal in der App.",
        "es": "Activa primero el inicio de sesión en dos pasos en Kiboto y empieza de nuevo desde la app.",
        "fr": "Activez d'abord la connexion en deux étapes dans Kiboto, puis recommencez depuis l'application.",
        "zh": "请先在 Kiboto 中开启两步登录，然后从应用重新开始。",
    },
    "back": {
        "en": "Back to {app}",
        "de": "Zurück zu {app}",
        "es": "Volver a {app}",
        "fr": "Retour à {app}",
        "zh": "返回 {app}",
    },
    "bad_title": {
        "en": "This sign-in link doesn't work",
        "de": "Dieser Anmeldelink funktioniert nicht",
        "es": "Este enlace de inicio de sesión no funciona",
        "fr": "Ce lien de connexion ne fonctionne pas",
        "zh": "此登录链接无效",
    },
    "bad_body": {
        "en": "The app sent an address Kiboto doesn't know. Ask an administrator to check the app's sign-in settings.",
        "de": "Die App hat eine Adresse gesendet, die Kiboto nicht kennt. Bitten Sie eine Administratorin oder einen Administrator, die Anmeldeeinstellungen der App zu prüfen.",
        "es": "La app envió una dirección que Kiboto no conoce. Pide a un administrador que revise los ajustes de inicio de sesión de la app.",
        "fr": "L'application a envoyé une adresse que Kiboto ne connaît pas. Demandez à un administrateur de vérifier ses réglages de connexion.",
        "zh": "该应用发送了 Kiboto 不认识的地址。请让管理员检查该应用的登录设置。",
    },
    "expired": {
        "en": "This sign-in took too long. Go back to the app and start again.",
        "de": "Diese Anmeldung hat zu lange gedauert. Gehen Sie zurück zur App und starten Sie noch einmal.",
        "es": "Este inicio de sesión tardó demasiado. Vuelve a la app y empieza de nuevo.",
        "fr": "Cette connexion a pris trop de temps. Revenez à l'application et recommencez.",
        "zh": "此次登录耗时过长。请回到应用重新开始。",
    },
    "out_title": {
        "en": "Signed out of {app}",
        "de": "Von {app} abgemeldet",
        "es": "Sesión cerrada en {app}",
        "fr": "Déconnecté de {app}",
        "zh": "已退出 {app}",
    },
    "out_body": {
        "en": "You are still signed in to Kiboto on this device.",
        "de": "Bei Kiboto sind Sie auf diesem Gerät weiter angemeldet.",
        "es": "Sigues con la sesión de Kiboto iniciada en este dispositivo.",
        "fr": "Vous êtes toujours connecté à Kiboto sur cet appareil.",
        "zh": "你在此设备上仍登录着 Kiboto。",
    },
    "out_kiboto": {
        "en": "Also sign out of Kiboto on this device",
        "de": "Auch bei Kiboto auf diesem Gerät abmelden",
        "es": "Cerrar también la sesión de Kiboto en este dispositivo",
        "fr": "Se déconnecter aussi de Kiboto sur cet appareil",
        "zh": "同时在此设备上退出 Kiboto",
    },
    "out_done": {
        "en": "You're signed out of Kiboto on this device.",
        "de": "Sie sind auf diesem Gerät von Kiboto abgemeldet.",
        "es": "Has cerrado la sesión de Kiboto en este dispositivo.",
        "fr": "Vous êtes déconnecté de Kiboto sur cet appareil.",
        "zh": "你已在此设备上退出 Kiboto。",
    },
    "an_app": {"en": "the app", "de": "der App", "es": "la app", "fr": "l'application", "zh": "该应用"},
    "role_admin": {
        "en": "an administrator",
        "de": "Administrator",
        "es": "administrador",
        "fr": "administrateur",
        "zh": "管理员",
    },
    "role_adult": {"en": "an adult", "de": "erwachsen", "es": "adulto", "fr": "adulte", "zh": "成年人"},
    "role_kid": {"en": "a child", "de": "ein Kind", "es": "un niño", "fr": "un enfant", "zh": "孩子"},
    "role_guest": {"en": "a guest", "de": "Gast", "es": "invitado", "fr": "invité", "zh": "访客"},
    "no_script": {
        "en": "This page needs JavaScript.",
        "de": "Diese Seite braucht JavaScript.",
        "es": "Esta página necesita JavaScript.",
        "fr": "Cette page a besoin de JavaScript.",
        "zh": "此页面需要 JavaScript。",
    },
    # sso-2: the e-mail with the code that confirms an address for apps
    "mail_title": {
        "en": "Your Kiboto confirmation code",
        "de": "Ihr Kiboto-Bestätigungscode",
        "es": "Tu código de confirmación de Kiboto",
        "fr": "Votre code de confirmation Kiboto",
        "zh": "你的 Kiboto 确认码",
    },
    "mail_body": {
        "en": "Your code is {code}. Type it in My account to let the apps you sign in to with Kiboto know this address. It works for 15 minutes. If you did not ask for it, you can ignore this e-mail.",
        "de": "Ihr Code lautet {code}. Geben Sie ihn unter „Mein Konto“ ein, damit die Apps, bei denen Sie sich mit Kiboto anmelden, diese Adresse erfahren. Er gilt 15 Minuten. Wenn Sie ihn nicht angefordert haben, können Sie diese E-Mail ignorieren.",
        "es": "Tu código es {code}. Escríbelo en Mi cuenta para que las apps en las que inicias sesión con Kiboto conozcan esta dirección. Sirve durante 15 minutos. Si no lo pediste, puedes ignorar este correo.",
        "fr": "Votre code est {code}. Saisissez-le dans Mon compte pour que les applications auxquelles vous vous connectez avec Kiboto connaissent cette adresse. Il est valable 15 minutes. Si vous ne l’avez pas demandé, ignorez cet e-mail.",
        "zh": "你的确认码是 {code}。在“我的账户”中输入它，让你用 Kiboto 登录的应用知道这个地址。15 分钟内有效。如果不是你请求的，可以忽略这封邮件。",
    },
}


def language(accept_language: str) -> str:
    for part in str(accept_language or "").split(","):
        code = part.split(";")[0].strip().lower()[:2]
        if code in LANGS:
            return code
    return "en"


def say(key: str, lang: str, **params: Any) -> str:
    """One text in `lang` (English when there is none), with {name} filled in."""
    words = WORDS[key]
    text = words.get(lang) or words["en"]
    for name, value in params.items():
        text = text.replace("{" + name + "}", str(value))
    return text
