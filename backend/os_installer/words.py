"""Everything the installer says, in Kiboto's five languages."""

from __future__ import annotations

LANGUAGES = (("en", "English"), ("de", "Deutsch"), ("es", "Español"), ("fr", "Français"), ("zh", "中文"))
_AT = {code: i for i, (code, _name) in enumerate(LANGUAGES)}
# the keyboard each language begins with, and the names of the ones to choose from
KEYBOARD_OF = {"en": "us", "de": "de", "es": "es", "fr": "fr", "zh": "us"}
KEYBOARDS = {
    "us": "English (US)", "gb": "English (UK)", "de": "Deutsch", "at": "Deutsch (Österreich)", "ch": "Schweiz",
    "es": "Español", "latam": "Español (Latinoamérica)", "fr": "Français", "be": "Belgique / België", "it": "Italiano",
    "pt": "Português", "br": "Português (Brasil)", "nl": "Nederlands", "dk": "Dansk", "se": "Svenska", "no": "Norsk",
    "fi": "Suomi", "pl": "Polski", "cz": "Čeština", "sk": "Slovenčina", "hu": "Magyar", "tr": "Türkçe",
}  # fmt: skip

_W: dict[str, tuple[str, str, str, str, str]] = {
    # --- every page
    "next": ("Next", "Weiter", "Siguiente", "Suivant", "下一步"),
    "back": ("Back", "Zurück", "Atrás", "Retour", "返回"),
    "net_cable": ("Network found, by cable", "Netzwerk gefunden, per Kabel", "Red encontrada, por cable", "Réseau trouvé, par câble", "已找到网络（网线）"),
    "net_none": ("No network yet", "Noch kein Netzwerk", "Todavía no hay red", "Pas encore de réseau", "还没有网络"),
    "keys": ("Tab: next   Enter: choose   Esc: back", "Tab: weiter   Enter: wählen   Esc: zurück", "Tab: siguiente   Intro: elegir   Esc: atrás", "Tab : suivant   Entrée : choisir   Échap : retour", "Tab：下一项   Enter：选择   Esc：返回"),
    # --- language
    "lang_head": ("Which language do you speak?", "Welche Sprache sprechen Sie?", "¿Qué idioma habla?", "Quelle langue parlez-vous ?", "你使用哪种语言？"),
    "lang_cap": ("Hello. Four questions, then Kiboto installs itself.", "Hallo. Vier Fragen, dann installiert sich Kiboto.", "Hola. Cuatro preguntas y Kiboto se instala.", "Bonjour. Quatre questions, puis Kiboto s’installe.", "你好。回答四个问题，Kiboto 就会自行安装。"),
    "keyboard": ("Keyboard", "Tastatur", "Teclado", "Clavier", "键盘"),
    "try_keys": ("Try a few keys here", "Hier ein paar Tasten ausprobieren", "Pruebe unas teclas aquí", "Essayez quelques touches ici", "在这里试几个键"),
    "phone_head": ("Rather do this on your phone?", "Lieber am Handy?", "¿Prefiere hacerlo en el móvil?", "Plutôt sur votre téléphone ?", "想用手机来设置？"),
    "phone_open": ("Open {address} at home, then type {code}.", "Zu Hause {address} öffnen, dann {code} eingeben.", "Abra {address} en casa y escriba {code}.", "Ouvrez {address} chez vous, puis tapez {code}.", "在家中打开 {address}，然后输入 {code}。"),
    "phone_scan": ("Scan this or open {address} at home, then type {code}.", "Dies scannen oder zu Hause {address} öffnen, dann {code} eingeben.", "Escanéelo o abra {address} en casa y escriba {code}.", "Scannez ceci ou ouvrez {address} chez vous, puis tapez {code}.", "扫描或在家中打开 {address}，然后输入 {code}。"),
    "phone_warns": ("The browser warns once, as this stick makes its own certificate. On a network you share with strangers, answer here instead.", "Der Browser warnt einmal, weil der Stick sein eigenes Zertifikat macht. In einem Netzwerk mit Fremden antworten Sie besser hier.", "El navegador avisa una vez, porque la memoria crea su propio certificado. En una red compartida con extraños, responda aquí.", "Le navigateur avertit une fois, car la clé crée son propre certificat. Sur un réseau partagé avec des inconnus, répondez ici.", "浏览器会提醒一次，因为安装盘使用自己生成的证书。如果网络里有陌生人，请直接在这里回答。"),
    "phone_off": ("The phone is off after too many wrong codes. Press F2 for a new code.", "Das Handy ist nach zu vielen falschen Codes aus. F2 macht einen neuen Code.", "El móvil está desactivado tras demasiados códigos incorrectos. Pulse F2 para un código nuevo.", "Le téléphone est désactivé après trop de codes faux. F2 donne un nouveau code.", "错误代码太多，手机设置已关闭。按 F2 获取新代码。"),
    "phone_there": ("A phone is answering the questions", "Ein Handy beantwortet die Fragen", "Un móvil está respondiendo las preguntas", "Un téléphone répond aux questions", "正在用手机回答问题"),
    "phone_cap": ("Nothing has been changed so far.", "Bisher wurde nichts geändert.", "Hasta ahora no se ha cambiado nada.", "Rien n’a été changé jusqu’ici.", "目前还没有做任何改动。"),
    "q_language": ("Language and keyboard", "Sprache und Tastatur", "Idioma y teclado", "Langue et clavier", "语言和键盘"),
    "q_disk": ("Disk for Kiboto", "Laufwerk für Kiboto", "Disco para Kiboto", "Disque de Kiboto", "给 Kiboto 用的硬盘"),
    "q_name": ("Name and password", "Name und Passwort", "Nombre y contraseña", "Nom et mot de passe", "名字和密码"),
    "q_check": ("The last question, before the disk is erased", "Die letzte Frage, bevor das Laufwerk gelöscht wird", "La última pregunta, antes de borrar el disco", "La dernière question, avant d’effacer le disque", "清空硬盘之前的最后一个问题"),
    "phone_take": ("Press any key to answer here again.", "Mit einer beliebigen Taste antworten Sie wieder hier.", "Pulse una tecla para volver a responder aquí.", "Appuyez sur une touche pour répondre ici.", "按任意键，回到这里回答。"),
    "ph_code_head": ("Type the code on the machine’s screen", "Geben Sie den Code vom Bildschirm des Geräts ein", "Escriba el código de la pantalla del equipo", "Tapez le code affiché sur la machine", "输入机器屏幕上的代码"),
    "ph_code_sub": ("So nobody else at home can set it up instead of you.", "So kann niemand sonst zu Hause es an Ihrer Stelle einrichten.", "Así nadie más en casa puede configurarlo en su lugar.", "Ainsi personne d’autre chez vous ne peut l’installer à votre place.", "这样家里的其他人就无法代替你进行设置。"),
    "ph_code": ("Code", "Code", "Código", "Code", "代码"),
    "ph_go": ("Go on", "Weiter", "Continuar", "Continuer", "继续"),
    "ph_wrong": ("That is not the code. {n} tries left.", "Das ist nicht der Code. Noch {n} Versuche.", "Ese no es el código. Quedan {n} intentos.", "Ce n’est pas le code. Encore {n} essais.", "代码不对。还可以试 {n} 次。"),
    "ph_new": ("Too many wrong codes. The machine’s screen shows a new one.", "Zu viele falsche Codes. Der Bildschirm des Geräts zeigt einen neuen.", "Demasiados códigos incorrectos. La pantalla del equipo muestra uno nuevo.", "Trop de codes faux. L’écran de la machine en affiche un nouveau.", "错误次数太多。机器屏幕上显示了新的代码。"),
    "ph_off_head": ("Go on at the machine", "Bitte am Gerät weitermachen", "Continúe en el equipo", "Continuez sur la machine", "请在机器上继续"),
    "ph_go_on": ("Its screen says what to do next.", "Auf seinem Bildschirm steht, was als Nächstes zu tun ist.", "Su pantalla dice qué hacer ahora.", "Son écran indique la suite.", "机器的屏幕上会说明下一步。"),
    "ph_off": ("There were too many wrong codes, so phones are turned off. Press F2 at the machine to allow one again.", "Es gab zu viele falsche Codes, deshalb sind Handys ausgeschaltet. Mit F2 am Gerät erlauben Sie wieder eines.", "Hubo demasiados códigos incorrectos y los móviles están desactivados. Pulse F2 en el equipo para permitir uno.", "Trop de codes faux : les téléphones sont désactivés. F2 sur la machine en autorise un à nouveau.", "错误代码太多，手机设置已关闭。在机器上按 F2 可以重新允许。"),
    "ph_other": ("Someone is already setting this machine up. To take over, press F2 at the machine and type the new code here.", "Jemand richtet dieses Gerät schon ein. Zum Übernehmen drücken Sie am Gerät F2 und geben hier den neuen Code ein.", "Alguien ya está configurando este equipo. Para tomar el control, pulse F2 en el equipo y escriba aquí el código nuevo.", "Quelqu’un installe déjà cette machine. Pour prendre la main, appuyez sur F2 sur la machine et tapez ici le nouveau code.", "已经有人在设置这台机器。要接管，请在机器上按 F2，然后在这里输入新代码。"),
    "ph_taken": ("The questions are being answered at the machine now.", "Die Fragen werden jetzt am Gerät beantwortet.", "Ahora se responden las preguntas en el equipo.", "Les questions sont maintenant traitées sur la machine.", "现在正在机器上回答问题。"),
    "ph_leave": ("You can close this page", "Sie können diese Seite schließen", "Puede cerrar esta página", "Vous pouvez fermer cette page", "你可以关闭此页面"),
    "ph_leave_sub": ("When it is done, the machine restarts and sets Kiboto up. A few minutes later you find Kiboto at {name}.local.", "Ist es fertig, startet das Gerät neu und richtet Kiboto ein. Ein paar Minuten später finden Sie Kiboto unter {name}.local.", "Al terminar, el equipo se reinicia y prepara Kiboto. Unos minutos después encontrará Kiboto en {name}.local.", "À la fin, la machine redémarre et prépare Kiboto. Quelques minutes plus tard, vous trouvez Kiboto à l’adresse {name}.local.", "完成后，机器会重启并设置 Kiboto。几分钟后，可以在 {name}.local 打开 Kiboto。"),
    "ph_done": ("The machine restarts and sets Kiboto up. In a few minutes, open Kiboto and sign in with the code on its screen.", "Das Gerät startet neu und richtet Kiboto ein. Öffnen Sie Kiboto in ein paar Minuten und melden Sie sich mit dem Code auf seinem Bildschirm an.", "El equipo se reinicia y prepara Kiboto. En unos minutos, abra Kiboto e inicie sesión con el código de su pantalla.", "La machine redémarre et prépare Kiboto. Dans quelques minutes, ouvrez Kiboto et connectez-vous avec le code affiché.", "机器会重启并设置 Kiboto。几分钟后打开 Kiboto，用屏幕上的代码登录。"),
    "ph_open": ("Open Kiboto", "Kiboto öffnen", "Abrir Kiboto", "Ouvrir Kiboto", "打开 Kiboto"),
    "ph_fix": ("Something is missing or can’t be used. Look at the marked places.", "Etwas fehlt oder geht so nicht. Sehen Sie sich die markierten Stellen an.", "Falta algo o no se puede usar. Mire los puntos marcados.", "Il manque quelque chose ou ce n’est pas utilisable. Voyez les endroits signalés.", "有内容缺失或无法使用，请查看标出的地方。"),
    # --- the install stick
    "st_11_head": ("The install stick is damaged or was changed", "Der Installationsstick ist beschädigt oder wurde verändert", "La memoria de instalación está dañada o se ha modificado", "La clé d’installation est endommagée ou a été modifiée", "安装盘已损坏或被改动"),
    "st_11": ("Download the install image again, check it as the install guide says, and write the stick again.", "Laden Sie das Installationsabbild noch einmal herunter, prüfen Sie es wie in der Anleitung beschrieben, und schreiben Sie den Stick neu.", "Descargue de nuevo la imagen de instalación, compruébela como indica la guía y vuelva a grabar la memoria.", "Téléchargez à nouveau l’image d’installation, vérifiez-la comme l’indique le guide, puis réécrivez la clé.", "请重新下载安装镜像，按安装指南检查后，重新写入安装盘。"),
    "st_12_head": ("This is not a Kiboto release", "Das ist keine von Kiboto veröffentlichte Version", "Esta no es una versión publicada por Kiboto", "Ce n’est pas une version publiée par Kiboto", "这不是 Kiboto 发布的版本"),
    "st_12": ("Kiboto did not sign what is on this stick. Download the install image from Kiboto’s release page and write the stick again.", "Was auf diesem Stick ist, hat Kiboto nicht signiert. Laden Sie das Installationsabbild von der Release-Seite von Kiboto herunter und schreiben Sie den Stick neu.", "Kiboto no ha firmado el contenido de esta memoria. Descargue la imagen de instalación de la página de versiones de Kiboto y vuelva a grabarla.", "Kiboto n’a pas signé le contenu de cette clé. Téléchargez l’image d’installation depuis la page des versions de Kiboto, puis réécrivez la clé.", "安装盘上的内容没有 Kiboto 的签名。请从 Kiboto 的发布页面下载安装镜像，然后重新写入安装盘。"),
    "st_13_head": ("The install stick could not be checked", "Der Installationsstick konnte nicht geprüft werden", "No se ha podido comprobar la memoria de instalación", "La clé d’installation n’a pas pu être vérifiée", "无法检查安装盘"),
    "st_13": ("Something on this machine or the stick stopped the check. Try another stick or another USB port.", "Etwas an diesem Gerät oder am Stick hat die Prüfung abgebrochen. Versuchen Sie es mit einem anderen Stick oder USB-Anschluss.", "Algo en este equipo o en la memoria ha detenido la comprobación. Pruebe con otra memoria o con otro puerto USB.", "Un problème sur la machine ou sur la clé a interrompu la vérification. Essayez une autre clé ou un autre port USB.", "这台机器或安装盘的问题中断了检查。请换一个安装盘或 USB 接口再试。"),
    "st_same": ("Nothing was installed and no disk was changed.", "Es wurde nichts installiert und kein Laufwerk verändert.", "No se ha instalado nada ni se ha modificado ningún disco.", "Rien n’a été installé et aucun disque n’a été modifié.", "没有安装任何内容，也没有改动任何硬盘。"),
    "own_head": ("Kiboto did not make this install image", "Dieses Installationsabbild stammt nicht von Kiboto", "Kiboto no ha hecho esta imagen de instalación", "Cette image d’installation ne vient pas de Kiboto", "这个安装镜像不是 Kiboto 制作的"),
    "own_say": ("Someone built it themselves. The stick is not damaged, but Kiboto can’t say what is on it. Go on only if you made it, or trust the person who did.", "Jemand hat es selbst gebaut. Der Stick ist nicht beschädigt, aber Kiboto kann nicht sagen, was darauf ist. Machen Sie nur weiter, wenn Sie es selbst gebaut haben oder der Person vertrauen.", "Alguien la ha creado por su cuenta. La memoria no está dañada, pero Kiboto no puede decir qué contiene. Continúe solo si la ha hecho usted o confía en quien la hizo.", "Quelqu’un l’a construite lui-même. La clé n’est pas endommagée, mais Kiboto ne peut pas dire ce qu’elle contient. Continuez seulement si vous l’avez faite ou si vous faites confiance à cette personne.", "它是由他人自行构建的。安装盘没有损坏，但 Kiboto 无法说明其中的内容。只有在它是你自己制作的，或者你信任制作者时，才继续。"),
    "own_go": ("Install anyway", "Trotzdem installieren", "Instalar de todos modos", "Installer quand même", "仍然安装"),
    # --- disk
    "disk_head": ("Where should Kiboto live?", "Wo soll Kiboto wohnen?", "¿Dónde debe vivir Kiboto?", "Où Kiboto doit-il habiter ?", "Kiboto 装在哪里？"),
    "disk_sub": ("Best on a small SSD of its own. That disk is erased. Your files go on the other drives, later.", "Am besten auf einer eigenen kleinen SSD. Dieses Laufwerk wird gelöscht. Ihre Dateien kommen später auf die anderen.", "Mejor en un SSD pequeño propio. Ese disco se borra. Sus archivos van después en los otros.", "De préférence sur un petit SSD à lui. Ce disque est effacé. Vos fichiers iront plus tard sur les autres.", "最好用一块单独的小固态硬盘。该硬盘会被清空。你的文件以后放在其他硬盘上。"),
    "disk_cap": ("The amber one is where Kiboto will live. The others are not touched.", "Im gelben wird Kiboto wohnen. Die anderen bleiben unberührt.", "En el ámbar vivirá Kiboto. Los otros no se tocan.", "Kiboto habitera dans le jaune. Les autres ne sont pas touchés.", "Kiboto 会装在黄色的那块上。其他硬盘不会动。"),
    "disk_cap_none": ("Choose the disk for Kiboto. Nothing is changed yet.", "Wählen Sie das Laufwerk für Kiboto. Noch wird nichts geändert.", "Elija el disco para Kiboto. Aún no se cambia nada.", "Choisissez le disque de Kiboto. Rien n’est encore changé.", "选择给 Kiboto 用的硬盘。现在还不会改动任何东西。"),
    "disk_looking": ("Looking for disks", "Laufwerke werden gesucht", "Buscando discos", "Recherche des disques", "正在查找硬盘"),
    "disk_nothing": ("No disk here can be used for Kiboto", "Hier ist kein Laufwerk für Kiboto geeignet", "Ningún disco sirve para Kiboto", "Aucun disque ne convient à Kiboto", "这里没有可供 Kiboto 使用的硬盘"),
    "disk_nothing_sub": ("The reasons are below. Put another disk in, or start “Install Kiboto” from the stick.", "Die Gründe stehen unten. Setzen Sie ein anderes Laufwerk ein oder starten Sie „Install Kiboto“ vom Stick.", "Los motivos están abajo. Ponga otro disco o inicie «Install Kiboto» desde la memoria.", "Les raisons sont ci-dessous. Mettez un autre disque ou lancez « Install Kiboto » depuis la clé.", "原因见下方。请装入另一块硬盘，或从安装盘启动“Install Kiboto”。"),
    "disk_ends": ("ends in {serial}", "endet auf {serial}", "termina en {serial}", "finit par {serial}", "尾号 {serial}"),
    "disk_more": ("{n} more in this list. The arrow keys go through it.", "{n} weitere in dieser Liste. Die Pfeiltasten blättern.", "{n} más en esta lista. Recórrala con las flechas.", "{n} de plus dans cette liste. Les flèches la parcourent.", "列表里还有 {n} 个，用方向键查看。"),
    "disk_ours": ("The disk ending in {ends} may hold Kiboto already, or an installation that was cut off. “Install Kiboto” in the start menu erases the whole disk.", "Auf dem Laufwerk mit der Endung {ends} ist vielleicht schon Kiboto oder eine Installation, die abgebrochen wurde. „Install Kiboto“ im Startmenü löscht das ganze Laufwerk.", "El disco que termina en {ends} quizá ya contiene Kiboto o una instalación interrumpida. «Install Kiboto», en el menú de inicio, borra el disco entero.", "Le disque finissant par {ends} contient peut-être déjà Kiboto ou une installation interrompue. « Install Kiboto », au menu de démarrage, efface tout le disque.", "尾号为 {ends} 的硬盘上可能已有 Kiboto，或是一次中断的安装。启动菜单里的“Install Kiboto”会清空整块硬盘。"),
    "disk_other_way": ("“Install Kiboto” in the start menu can erase a disk that is refused here.", "„Install Kiboto“ im Startmenü kann auch ein Laufwerk löschen, das hier abgelehnt wird.", "«Install Kiboto», en el menú de inicio, puede borrar un disco que aquí se rechaza.", "« Install Kiboto », au menu de démarrage, peut effacer un disque refusé ici.", "启动菜单里的“Install Kiboto”可以清空在这里被拒绝的硬盘。"),
    "tag_best": ("Best choice", "Beste Wahl", "Mejor opción", "Meilleur choix", "最佳选择"),
    "tag_erased": ("Would be erased", "Würde gelöscht", "Se borraría", "Serait effacé", "会被清空"),
    "tag_empty": ("Nothing recognized", "Nichts Bekanntes", "Nada reconocido", "Rien de reconnu", "未识别到内容"),
    "tag_kept": ("Left alone", "Bleibt unberührt", "No se toca", "Pas touché", "不会动"),
    "encrypt": ("Encrypt this disk", "Dieses Laufwerk verschlüsseln", "Cifrar este disco", "Chiffrer ce disque", "加密这块硬盘"),
    "encrypt_sub": ("Kiboto asks for a passphrase at every start, at the machine.", "Kiboto fragt bei jedem Start am Gerät nach einer Passphrase.", "Kiboto pide una frase de contraseña en cada inicio, en el equipo.", "Kiboto demande une phrase secrète à chaque démarrage, sur la machine.", "每次启动时，Kiboto 会在本机上要求输入口令。"),
    "passphrase": ("Passphrase", "Passphrase", "Frase de contraseña", "Phrase secrète", "口令"),
    "once_more": ("Once more", "Noch einmal", "Otra vez", "Encore une fois", "再输入一次"),
    "passphrase_hint": ("Without it nobody opens this disk, not even Kiboto", "Ohne sie öffnet niemand dieses Laufwerk, auch Kiboto nicht", "Sin ella nadie abre este disco, ni siquiera Kiboto", "Sans elle, personne n’ouvre ce disque, pas même Kiboto", "没有它，谁也打不开这块硬盘，包括 Kiboto"),
    # --- what is on a disk
    "has_empty": ("nothing recognized on it", "nichts Bekanntes darauf", "no se reconoce nada en él", "rien de reconnu dessus", "未识别到内容"),
    "has_windows": ("has Windows on it", "enthält Windows", "tiene Windows", "contient Windows", "装有 Windows"),
    "has_files": ("has files on it", "enthält Dateien", "tiene archivos", "contient des fichiers", "有文件"),
    "has_files_named": ("has files on it (“{name}”)", "enthält Dateien („{name}“)", "tiene archivos («{name}»)", "contient des fichiers (« {name} »)", "有文件（“{name}”）"),
    "has_parts": ("divided, nothing recognized on it", "eingeteilt, nichts Bekanntes darauf", "con particiones, no se reconoce nada en él", "partitionné, rien de reconnu dessus", "已分区，未识别到内容"),
    "small_recommended": ("under 64 GB (64 GB recommended)", "unter 64 GB (64 GB empfohlen)", "menos de 64 GB (se recomiendan 64 GB)", "moins de 64 Go (64 Go recommandés)", "小于 64 GB（建议 64 GB）"),
    # --- why a disk can't be used
    "why_pool": ("holds a storage pool", "enthält einen Speicherpool", "contiene un grupo de almacenamiento", "contient un pool de stockage", "属于一个存储池"),
    "why_pool_named": ("holds a storage pool named “{name}”", "enthält den Speicherpool „{name}“", "contiene el grupo de almacenamiento «{name}»", "contient le pool de stockage « {name} »", "属于存储池“{name}”"),
    "why_locked": ("encrypted: Kiboto can’t see what is on it", "verschlüsselt: Kiboto sieht nicht, was darauf ist", "cifrado: Kiboto no ve lo que contiene", "chiffré : Kiboto ne voit pas son contenu", "已加密：Kiboto 看不到里面的内容"),
    "why_unknown": ("holds something Kiboto can’t read", "enthält etwas, das Kiboto nicht lesen kann", "contiene algo que Kiboto no puede leer", "contient quelque chose que Kiboto ne sait pas lire", "里面有 Kiboto 无法识别的内容"),
    "why_stick": ("the stick Kiboto is installed from", "der Stick, von dem Kiboto installiert wird", "la memoria desde la que se instala Kiboto", "la clé d’installation de Kiboto", "正在用来安装 Kiboto 的安装盘"),
    "why_usb": ("on USB: Kiboto needs a disk inside the machine", "an USB: Kiboto braucht ein Laufwerk im Gerät", "por USB: Kiboto necesita un disco interno", "en USB : il faut à Kiboto un disque interne", "USB 硬盘：Kiboto 需要机器内部的硬盘"),
    "why_used": ("in use right now", "wird gerade benutzt", "en uso ahora mismo", "utilisé en ce moment", "正在使用中"),
    "why_small": ("too small: Kiboto needs 16 GB", "zu klein: Kiboto braucht 16 GB", "demasiado pequeño: Kiboto necesita 16 GB", "trop petit : il faut 16 Go à Kiboto", "太小：Kiboto 需要 16 GB"),
    "why_readonly": ("can’t be written to", "lässt sich nicht beschreiben", "no se puede escribir en él", "impossible d’y écrire", "无法写入"),
    "why_serial": ("has no serial number of its own to know it by", "hat keine eigene Seriennummer, an der es zu erkennen ist", "no tiene número de serie propio para reconocerlo", "n’a pas de numéro de série propre pour le reconnaître", "没有可供识别的唯一序列号"),
    "why_silent": ("does not answer: check its cable and power", "antwortet nicht: Kabel und Strom prüfen", "no responde: revise el cable y la corriente", "ne répond pas : vérifiez câble et alimentation", "没有响应：请检查数据线和电源"),
    # --- name and password
    "name_head": ("Name it, and choose a password", "Name und Passwort wählen", "Póngale nombre y contraseña", "Un nom et un mot de passe", "取个名字，设个密码"),
    "name_cap": ("You open Kiboto at this name from any device at home.", "Unter diesem Namen öffnen Sie Kiboto von jedem Gerät zu Hause.", "Con este nombre abre Kiboto desde cualquier dispositivo de casa.", "À ce nom, vous ouvrez Kiboto depuis tout appareil de la maison.", "在家里的任何设备上，用这个名字打开 Kiboto。"),
    "name": ("Name of this Kiboto", "Name dieses Kiboto", "Nombre de este Kiboto", "Nom de ce Kiboto", "这台 Kiboto 的名字"),
    "name_hint": ("You open it at {name}.local", "Sie öffnen es unter {name}.local", "Se abre en {name}.local", "Vous l’ouvrez à {name}.local", "用 {name}.local 打开"),
    "name_bad": ("Letters a to z, digits and hyphens; a letter first", "Buchstaben a bis z, Ziffern, Bindestriche; zuerst ein Buchstabe", "Letras de la a a la z, cifras y guiones; primero una letra", "Lettres de a à z, chiffres, tirets ; d’abord une lettre", "只能用 a–z、数字和连字符，以字母开头"),
    "password": ("Password", "Passwort", "Contraseña", "Mot de passe", "密码"),
    "show": ("F3: show", "F3: zeigen", "F3: mostrar", "F3 : afficher", "F3：显示"),
    "hide": ("F3: hide", "F3: verbergen", "F3: ocultar", "F3 : masquer", "F3：隐藏"),
    "pw_ok": ("Strong enough", "Stark genug", "Suficientemente segura", "Assez solide", "强度足够"),
    "pw_short": ("At least {n} characters", "Mindestens {n} Zeichen", "Al menos {n} caracteres", "Au moins {n} caractères", "至少 {n} 个字符"),
    "pw_common": ("One of the most used passwords: choose another", "Eines der häufigsten Passwörter: wählen Sie ein anderes", "Es de las más usadas: elija otra", "Un des plus utilisés : choisissez-en un autre", "这是最常见的密码之一，请换一个"),
    "pw_same": ("The same", "Gleich", "Iguales", "Identique", "一致"),
    "pw_differs": ("Not the same yet", "Noch nicht gleich", "Todavía no coinciden", "Pas encore identique", "还不一致"),
    "pw_signs": ("Only signs every keyboard can type at the start", "Nur Zeichen, die sich beim Start tippen lassen", "Solo signos que se pueden escribir al iniciar", "Seulement des signes tapables au démarrage", "只能用启动时可以输入的字符"),
    "pw_for": ("For this machine’s own screen", "Für den Bildschirm dieses Geräts", "Para la pantalla de este equipo", "Pour l’écran de cette machine", "用于这台机器自己的屏幕"),
    "pw_for_sub": ("You sign in with it as “root” for repairs, when Kiboto’s page does not open. Your own account you make in Kiboto, with a code this screen shows then.", "Damit melden Sie sich als „root“ für Reparaturen an, wenn Kibotos Seite nicht aufgeht. Ihr eigenes Konto legen Sie in Kiboto an, mit einem Code, den dieser Bildschirm dann zeigt.", "Con ella entra como «root» para reparaciones, cuando la página de Kiboto no abre. Su propia cuenta la crea en Kiboto, con un código que esta pantalla mostrará.", "Il sert à entrer comme « root » pour réparer, quand la page de Kiboto ne s’ouvre pas. Votre compte se crée dans Kiboto, avec un code que cet écran affichera.", "当 Kiboto 页面打不开时，用它以“root”登录进行修复。你自己的账户在 Kiboto 里创建，到时这个屏幕会显示一个代码。"),
    # --- the last look
    "check_head": ("Check this before it starts", "Bitte prüfen, bevor es losgeht", "Revíselo antes de empezar", "Vérifiez avant de commencer", "开始前请检查"),
    "check_cap": ("Last look. Nothing has been changed so far.", "Letzter Blick. Bisher wurde nichts geändert.", "Última mirada. Hasta ahora no se ha cambiado nada.", "Dernier regard. Rien n’a été changé jusqu’ici.", "最后确认。目前还没有做任何改动。"),
    "gone": ("Erased for good", "Endgültig gelöscht", "Se borra para siempre", "Effacé pour de bon", "将被永久清空"),
    "kept": ("Left alone", "Bleibt unberührt", "No se toca", "Pas touché", "不会动"),
    "nothing_on_it": ("Kiboto recognizes nothing on it. If there is something, it goes too.", "Kiboto erkennt nichts darauf. Ist doch etwas da, geht es auch verloren.", "Kiboto no reconoce nada en él. Si hay algo, también se pierde.", "Kiboto n’y reconnaît rien. S’il y a quelque chose, ce sera perdu aussi.", "Kiboto 没有识别到内容。如果里面有东西，也会一并消失。"),
    "all_goes": ("It {has}. All of it goes.", "Es {has}. Alles davon wird gelöscht.", "{has}. Todo se borra.", "Il {has}. Tout sera effacé.", "它{has}，全部会被清空。"),
    "no_others": ("There is no other disk in this machine.", "In diesem Gerät ist kein anderes Laufwerk.", "No hay otro disco en este equipo.", "Il n’y a pas d’autre disque dans cette machine.", "这台机器里没有其他硬盘。"),
    "and_more": ("and {n} more", "und {n} weitere", "y {n} más", "et {n} de plus", "另外还有 {n} 个"),
    "row_lang": ("Language and keyboard", "Sprache und Tastatur", "Idioma y teclado", "Langue et clavier", "语言和键盘"),
    "row_name": ("Name", "Name", "Nombre", "Nom", "名字"),
    "row_name_is": ("{name}, opened at {name}.local", "{name}, zu öffnen unter {name}.local", "{name}, se abre en {name}.local", "{name}, à ouvrir à {name}.local", "{name}，用 {name}.local 打开"),
    "row_crypt": ("Encryption", "Verschlüsselung", "Cifrado", "Chiffrement", "加密"),
    "crypt_off": ("Off", "Aus", "No", "Non", "关"),
    "crypt_on": ("On, with a passphrase at every start", "An, mit Passphrase bei jedem Start", "Sí, con frase de contraseña en cada inicio", "Oui, avec phrase secrète à chaque démarrage", "开，每次启动需要口令"),
    "change": ("Change", "Ändern", "Cambiar", "Modifier", "更改"),
    "erase": ("Erase this disk and install", "Laufwerk löschen und installieren", "Borrar este disco e instalar", "Effacer ce disque et installer", "清空这块硬盘并安装"),
    "power_cut": ("Leave the machine on until it restarts. If the power fails before that, start from the stick again and choose “Install Kiboto”.", "Lassen Sie das Gerät an, bis es neu startet. Fällt vorher der Strom aus, starten Sie wieder vom Stick und wählen „Install Kiboto“.", "No apague el equipo hasta que reinicie. Si se va la luz antes, arranque de nuevo desde la memoria y elija «Install Kiboto».", "Laissez la machine allumée jusqu’au redémarrage. Si le courant manque avant, redémarrez depuis la clé et choisissez « Install Kiboto ».", "在重启之前请不要关机。如果中途断电，请重新从安装盘启动，并选择“Install Kiboto”。"),
    # --- installing
    "work_head": ("Installing Kiboto", "Kiboto wird installiert", "Instalando Kiboto", "Installation de Kiboto", "正在安装 Kiboto"),
    "work_sub": ("This takes a few minutes.", "Das dauert ein paar Minuten.", "Esto tarda unos minutos.", "Cela prend quelques minutes.", "需要几分钟。"),
    "work_cap": ("You can leave now. It restarts by itself when it is done.", "Sie können jetzt gehen. Es startet von selbst neu, wenn es fertig ist.", "Ya puede irse. Se reinicia solo cuando termina.", "Vous pouvez partir. La machine redémarre d’elle-même à la fin.", "你可以离开了。完成后会自动重启。"),
    "s_check": ("Checking the install stick", "Installationsstick wird geprüft", "Comprobando la memoria de instalación", "Vérification de la clé d’installation", "检查安装盘"),
    "s_disk": ("Preparing the disk", "Laufwerk wird vorbereitet", "Preparando el disco", "Préparation du disque", "准备硬盘"),
    "s_copy": ("Copying Kiboto", "Kiboto wird kopiert", "Copiando Kiboto", "Copie de Kiboto", "复制 Kiboto"),
    "s_start": ("Making it start by itself", "Selbstständigen Start einrichten", "Haciendo que arranque solo", "Mise en place du démarrage", "设置自动启动"),
    "s_restart": ("Restarting", "Neustart", "Reiniciando", "Redémarrage", "重启"),
    "details": ("D: show the details", "D: Einzelheiten zeigen", "D: ver los detalles", "D : voir les détails", "D：显示详情"),
    # --- done
    "done_head": ("Kiboto is installed", "Kiboto ist installiert", "Kiboto está instalado", "Kiboto est installé", "Kiboto 已安装"),
    "done_sub": ("Take out the USB stick. This machine restarts in {n} seconds and sets Kiboto up, which takes a few more minutes.", "Ziehen Sie den USB-Stick ab. Dieses Gerät startet in {n} Sekunden neu und richtet Kiboto ein. Das dauert noch ein paar Minuten.", "Retire la memoria USB. Este equipo se reinicia en {n} segundos y prepara Kiboto, lo que tarda unos minutos más.", "Retirez la clé USB. Cette machine redémarre dans {n} secondes et prépare Kiboto, encore quelques minutes.", "请拔出安装盘。机器将在 {n} 秒后重启并设置 Kiboto，还需要几分钟。"),
    "done_cap": ("Nice to meet you.", "Schön, Sie kennenzulernen.", "Encantado de conocerle.", "Ravi de vous rencontrer.", "很高兴认识你。"),
    "done_open": ("Then, on your phone or computer, open", "Öffnen Sie dann am Handy oder Computer", "Después, en su móvil u ordenador, abra", "Ensuite, sur votre téléphone ou ordinateur, ouvrez", "然后在手机或电脑上打开"),
    "done_code": ("and sign in with the code this screen shows then.", "und melden Sie sich mit dem Code an, den dieser Bildschirm dann zeigt.", "e inicie sesión con el código que esta pantalla mostrará.", "et connectez-vous avec le code que cet écran affichera.", "并用这个屏幕届时显示的代码登录。"),
    "off_instead": ("Turn off instead", "Lieber ausschalten", "Apagar en su lugar", "Éteindre plutôt", "改为关机"),
    "restart_now": ("Restart now", "Jetzt neu starten", "Reiniciar ahora", "Redémarrer", "立即重启"),
    # --- it stopped
    "stop_head": ("Kiboto was not installed", "Kiboto wurde nicht installiert", "Kiboto no se ha instalado", "Kiboto n’a pas été installé", "Kiboto 没有安装"),
    "stop_changed": ("The disk is not as it was shown. Nothing has been erased.", "Das Laufwerk ist nicht mehr so, wie es gezeigt wurde. Es wurde nichts gelöscht.", "El disco no es como se mostró. No se ha borrado nada.", "Le disque n’est plus comme affiché. Rien n’a été effacé.", "硬盘与之前显示的不一样了。没有清空任何内容。"),
    "stop_cap": ("Better to ask than to erase the wrong disk.", "Lieber nachfragen als das falsche Laufwerk löschen.", "Mejor preguntar que borrar el disco equivocado.", "Mieux vaut demander que d’effacer le mauvais disque.", "宁可多问一句，也不要清错硬盘。"),
    "stop_disk": ("The chosen disk", "Das gewählte Laufwerk", "El disco elegido", "Le disque choisi", "所选的硬盘"),
    "stop_gone": ("It is not there any more.", "Es ist nicht mehr da.", "Ya no está.", "Il n’est plus là.", "它已经不在了。"),
    "stop_other": ("Another disk is in its place now.", "An seiner Stelle ist jetzt ein anderes Laufwerk.", "Ahora hay otro disco en su lugar.", "Un autre disque est à sa place.", "现在它的位置上是另一块硬盘。"),
    "stop_marks": ("What is on it has changed since the question.", "Was darauf ist, hat sich seit der Frage geändert.", "Lo que contiene ha cambiado desde la pregunta.", "Son contenu a changé depuis la question.", "自提问以来，里面的内容变了。"),
    "stop_others": ("Another disk could not be protected from writing.", "Ein anderes Laufwerk ließ sich nicht vor dem Schreiben schützen.", "No se ha podido proteger otro disco contra la escritura.", "Un autre disque n’a pas pu être protégé en écriture.", "无法为另一块硬盘启用写保护。"),
    "stop_again": ("The questions had to begin again.", "Die Fragen mussten von vorn beginnen.", "Las preguntas han tenido que empezar de nuevo.", "Les questions ont dû recommencer.", "问题需要重新回答。"),
    "stop_why": ("It {why}.", "Es {why}.", "{why}.", "Il {why}.", "它{why}。"),
    "stop_look": ("Look at the disks again", "Laufwerke noch einmal ansehen", "Mirar los discos otra vez", "Revoir les disques", "重新查看硬盘"),
    "stop_off": ("Switch off", "Ausschalten", "Apagar", "Éteindre", "关机"),
    "stuck_head": ("The installation stopped", "Die Installation ist stehen geblieben", "La instalación se detuvo", "L’installation s’est arrêtée", "安装停止了"),
    "stuck_sub": ("Debian’s installer reported an error. What it says is on its own page.", "Debians Installationsprogramm hat einen Fehler gemeldet. Was es sagt, steht auf seiner eigenen Seite.", "El instalador de Debian ha dado un error. Lo que dice está en su propia página.", "L’installateur de Debian signale une erreur. Son message est sur sa propre page.", "Debian 安装程序报告了错误。详细内容在它自己的页面上。"),
    "stuck_erased": ("The chosen disk is erased already. Kiboto does not start from it: start from the stick again and choose “Install Kiboto”.", "Das gewählte Laufwerk ist schon gelöscht. Kiboto startet nicht davon: Starten Sie wieder vom Stick und wählen Sie „Install Kiboto“.", "El disco elegido ya está borrado. Kiboto no arranca desde él: arranque de nuevo desde la memoria y elija «Install Kiboto».", "Le disque choisi est déjà effacé. Kiboto n’en démarre pas : redémarrez depuis la clé et choisissez « Install Kiboto ».", "所选硬盘已经被清空。Kiboto 无法从它启动：请重新从安装盘启动，并选择“Install Kiboto”。"),
    "stuck_whole": ("No disk was changed.", "Es wurde kein Laufwerk geändert.", "No se ha cambiado ningún disco.", "Aucun disque n’a été changé.", "没有改动任何硬盘。"),
    "stuck_damaged": ("Kiboto did not arrive whole on the disk. The stick or the disk may be failing: write the image to another stick, start from it and choose “Install Kiboto”.", "Kiboto ist nicht vollständig auf dem Laufwerk angekommen. Der Stick oder das Laufwerk ist möglicherweise defekt: Schreiben Sie das Abbild auf einen anderen Stick, starten Sie davon und wählen Sie „Install Kiboto“.", "Kiboto no ha llegado completo al disco. Puede que la memoria o el disco estén fallando: grabe la imagen en otra memoria, arranque desde ella y elija «Install Kiboto».", "Kiboto n’est pas arrivé entier sur le disque. La clé ou le disque est peut-être défaillant : écrivez l’image sur une autre clé, démarrez dessus et choisissez « Install Kiboto ».", "Kiboto 没有完整写入硬盘。安装盘或硬盘可能有故障：请把镜像写入另一个安装盘，从它启动，并选择“Install Kiboto”。"),
    "see_details": ("Show the details", "Einzelheiten zeigen", "Ver los detalles", "Voir les détails", "显示详情"),
}  # fmt: skip


def say(key: str, lang: str, **more: object) -> str:
    said = _W[key][_AT.get(lang, 0)]
    return said.format(**more) if more else said


def size(n: int, lang: str = "en") -> str:
    """A disk's size as it is printed on it: 250 GB, 8 TB, 1.5 TB."""
    unit, length = ("TB", 10**12) if n >= 995 * 10**9 else ("GB", 10**9)
    value = n / length
    shown = f"{round(value, 1):g}" if unit == "TB" else str(round(value))
    if lang in ("de", "es", "fr"):
        shown = shown.replace(".", ",")
    return f"{shown} {unit.replace('B', 'o') if lang == 'fr' else unit}"
