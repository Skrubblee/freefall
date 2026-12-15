# Fritt fall

Röststyrd computer use för Windows. Den ser skärmen som en ström av bildrutor och styr datorn med riktig mus och riktigt tangentbord.

## Starta

Dubbelklicka på `starta.bat`, eller kör den från en terminal. Python-miljön ligger i
`C:\Users\<du>\.fritt-fall\venv`, eftersom Windows inte kan ladda ljud- och Whisper-biblioteken från
alltför långa sökvägar.

```powershell
.\starta.bat
```

Det här läget kör via **Claude Code på din Claude-prenumeration**. Ingen API-nyckel behövs, bara att du är inloggad i Claude Code.

Snabbare läge direkt mot Claude API (betalas per token, kräver `ANTHROPIC_API_KEY` eller `ant auth login`):

```powershell
.\starta.bat --motor api
.\starta.bat --motor api --snabbast
```

Med **Dexter** som snabba händer för musen:

```powershell
.\starta.bat --dexter
```

## Styrning

| Gör så här | Händer |
|---|---|
| Säg **"Hej Claude"** och sedan kommandot | Röstkommando. Säger du bara "Hej Claude" lyssnar den i 6 sekunder |
| Prata inom **5 s** efter att Claude gjort klart | Följdkommando utan "Hej Claude" (`--lyssna-efter 0` stänger av) |
| Håll in **höger Ctrl** och prata, släpp | Röstkommando utan väckningsord (Whisper körs lokalt, ljudet lämnar inte datorn) |
| Skriv i konsolen + Enter | Textkommando |
| Prata eller skriv medan den jobbar | Rättar eller ändrar uppgiften direkt |
| **Rör musen** | Du tar över, agenten stannar |
| **Esc två gånger** snabbt | Nödstopp |
| `ny` | Glömmer tidigare sammanhang |
| `avsluta` | Stänger |

Innan den skickar, publicerar, raderar, köper eller ändrar inställningar visar den en nedräkning på 4 sekunder som du kan avbryta.

Orben högst upp på skärmen visar läget. Den är nästan genomskinlig i vila, blå när den lyssnar, tänker eller gör något, grön när den är klar och röd vid fel eller stopp. `--utan-vakeord` stänger av "Hej Claude".

## Dexter (lokal musmodell)

Med `--dexter` startar Fritt fall [Dexter-1 0.8B](https://huggingface.co/SteelmanLabs/Dexter-1-0.8B) från Steelman Labs (Apache 2.0) på grafikkortet. Claude bestämmer vad som ska göras och skriver till exempel `Click the "Subscribe" button`. Dexter ser skärmen som video och styr pekaren dit i realtid. Tangentbordet sköts som vanligt, och om Dexter missar eller inte är redo används vanliga koordinater.

- Servern ligger i `%USERPROFILE%\.fritt-fall\dexter\server` och lyssnar bara på 127.0.0.1, med en slumpad nyckel. Loggen hamnar i `%USERPROFILE%\.fritt-fall\dexter-server.log`.
- Den tar 30–70 sekunder att starta. Fritt fall fungerar som vanligt under tiden.
- Den använder cirka 2–3 GB grafikminne tillsammans med Whisper.
- Uppmätt på RTX 5060: ett modellanrop tar cirka 210 ms, och ett klick på en namngiven knapp tar 0,3 sekunder från instruktion till klick.
- På Windows behövs `triton-windows` och `flash-linear-attention` i serverns miljö för att det ska gå snabbt. Utan dem tar varje anrop cirka 1 sekund.

## Hur den är byggd

- `screen.py`: fångar skärmen cirka 15 gånger per sekund, så det finns alltid en färsk bild. Den skickas nedskalad till 1366x768.
- `actions.py`: mus och tangentbord (pynput) och vakthunden som märker när du rör musen.
- `overlay.py`: statusrad, orange ram, klickringar, markeringar och nedräkning. Den går att klicka igenom och döljs från skärmbilderna.
- `voice.py`: väckningsordet "Hej Claude" och tryck-för-att-prata, med faster-whisper på grafikkortet (CUDA-biblioteken kommer från pip-paketen `nvidia-cublas-cu12` och `nvidia-cudnn-cu12`).
- `orb.py`: den glödande orben, ett eget lager-fönster med genomskinlighet per pixel.
- `dexter.py`: Windows-klient för Dexter. Den återanvänder Steelman Labs sessionslogik och lägger till Windows-mus och skärmbilder.
- `subscription.py`: prenumerationsläget. En lokal MCP-server ger Claude Code verktygen `act`, `screenshot`, `zoom`, `annotate` och `confirm_sensitive_action`. Claude Codes egna verktyg (Bash, filer, webb) är avstängda.
- `agent.py`: API-läget. Kör åtgärder medan svaret strömmar, skickar en färsk bild efter varje tur och använder promptcache och valfritt snabbläge.

## Bra att veta

- Den styr din riktiga dator. Ha inget känsligt öppet som du inte vill att den ska se eller röra.
- Den ser alla skärmar: i början av en uppgift kan Claude ta en översiktsbild av alla skärmar och sedan byta till den skärm den ska jobba på (skärm 1 = längst till vänster). Den orange ramen visar vilken skärm den styr. Dexter fungerar bara på huvudskärmen; på de andra klickar Claude med koordinater.
- Första starten laddar ned Whisper-modellen `large-v3-turbo` (cirka 1,6 GB), som är bäst på svenska. Den tolkar på cirka 0,2 s. `--whisper small` är cirka 0,1 s snabbare men hör sämre.
- Claude Code hålls igång i bakgrunden mellan kommandona, och varje kommando skickas med en färsk skärmbild. En enkel fråga om skärmen tar därför cirka 1,3 s. Efter ett stopp startas processen om med samma sammanhang. `ny` börjar en helt ny konversation.
