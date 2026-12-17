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
| Säg **"Hej Claude, lyssna alltid"** (eller `alltid` i konsolen, eller starta med `--alltid-lyssna`) | Alltid-lyssna-läget: inget väckningsord behövs. Den reagerar bara när du pratar *med* den, inte när du pratar med någon annan eller när en video låter. Av: "sluta lyssna hela tiden" |
| Håll in **vänster Alt** (eller höger Ctrl) och prata, släpp | Röstkommando utan väckningsord (Whisper körs lokalt, ljudet lämnar inte datorn) |
| Skriv i konsolen + Enter | Textkommando |
| Prata eller skriv medan den jobbar | Rättar eller ändrar uppgiften direkt |
| **Rör musen** | Du tar över, agenten stannar |
| **Esc två gånger** snabbt | Nödstopp |
| `alltid` | Slår på/av alltid-lyssna-läget |
| Säg **"pausa"**, **"scrolla ner"**, **"helskärm"**, **"stäng fliken"** … | Snabbkommando: görs direkt utan Claude (se nedan) |
| Säg **"Kom ihåg att …"** / **"Glöm …"** | Minne som finns kvar nästa gång |
| Högerklicka på **ikonen vid klockan** | Pausa mikrofonen, alltid lyssna, ny konversation, öppna minnet, starta med Windows, avsluta |
| `minne` | Visar vad den kommer ihåg |
| `ny` | Glömmer tidigare sammanhang |
| `avsluta` | Stänger |

Innan den skickar, publicerar, raderar, köper eller ändrar inställningar visar den en nedräkning på 4 sekunder som du kan avbryta.

Orben högst upp på skärmen visar läget: en levande, böljande bubbla i himmelsblått och vitt. Den är liten och genomskinlig i vila och lyser upp när du pratar med den eller när den jobbar. Den växer med din röst när den lyssnar, snurrar snabbare när den tänker och får en röd ton vid fel eller stopp. `--utan-vakeord` stänger av "Hej Claude".

Fritt fall har en egen blå muspekare med en "Claude"-lapp. Din pekare står kvar där du har den; vid ett klick hoppar den dit i några hundradels sekunder och tillbaka. `--min-mus` ger det gamla beteendet.

### Alltid lyssna

Allt du säger skrivs ut lokalt av Whisper. Utfyllnad ("mm", "ja") och sådant Whisper hittar på i tystnad slängs direkt. Resten läses av ett snabbt filter, Claude Haiku via samma prenumeration (cirka 0,7 s), som får se vad som sades nyss, vilket fönster som är aktivt och om datorn spelar ljud just nu. Den avgör om det var till Claude. Är den osäker gör den ingenting. "Hej Claude" fungerar som vanligt och går förbi filtret.

### Snabbkommandon

Korta, vanliga kommandon görs direkt utan att fråga Claude: pausa, spela, helskärm, lämna helskärm, stäng fliken, ny flik, gå tillbaka och scrolla upp eller ner (lite eller mycket). Scrollning görs med musen mitt i det aktiva fönstret, på vilken skärm som helst. Klick på knappar görs av Dexter, så de kräver `--dexter` och att fönstret ligger på huvudskärmen. Bara hela, korta meningar räknas: "pausa videon" är ett snabbkommando, men "pausa videon och skicka länken till Anna" går till Claude. Missar Dexter tar Claude över. I alltid-lyssna-läget hoppar snabbkommandon över filtret. Nästa gång du pratar med Claude får den veta vad som gjorts.

### Minne

Säg "Kom ihåg att jag vill ha YouTube på 1,5x hastighet" så sparas det i `%USERPROFILE%\.fritt-fall\minne.md`, en sak per rad. Claude läser filen varje gång den startar. Säg "Glöm det om YouTube" eller "glöm allt" för att ta bort. Du kan också öppna filen från ikonen och ändra den själv. Lösenord, koder, kortnummer och personnummer sparas aldrig, och Claude sparar bara det du själv ber om, aldrig sådant som står på skärmen.

### Ikon och autostart

Ikonen vid klockan är en liten himmelsbubbla (grå när mikrofonen är pausad). Med **Starta med Windows** startar Fritt fall när du loggar in, med samma inställningar som du startade det med, men utan konsolfönster. Utskrifterna hamnar då i `%USERPROFILE%\.fritt-fall\fritt-fall.log`, och du avslutar från ikonen. `--utan-ikon` stänger av ikonen.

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
- `overlay.py`: statusbubbla, markeringar och nedräkning. Den går att klicka igenom och döljs från skärmbilderna.
- `bubble.py`, `cursor.py`: den lilla statusbubblan under orben och Fritt falls egen muspekare.
- `intent.py`: filtret i alltid-lyssna-läget.
- `quick.py`: snabbkommandon som görs utan Claude.
- `memory.py`: minnet mellan gångerna.
- `tray.py`: ikonen vid klockan och starten med Windows.
- `voice.py`: väckningsordet "Hej Claude" och tryck-för-att-prata, med faster-whisper på grafikkortet (CUDA-biblioteken kommer från pip-paketen `nvidia-cublas-cu12` och `nvidia-cudnn-cu12`).
- `orb.py`: den glödande orben, ett eget lager-fönster med genomskinlighet per pixel.
- `dexter.py`: Windows-klient för Dexter. Den återanvänder Steelman Labs sessionslogik och lägger till Windows-mus och skärmbilder.
- `subscription.py`: prenumerationsläget. En lokal MCP-server ger Claude Code verktygen `act`, `screenshot`, `zoom`, `annotate`, `confirm_sensitive_action`, `remember` och `forget`. Claude Codes egna verktyg (Bash, filer, webb) är avstängda.
- `agent.py`: API-läget. Kör åtgärder medan svaret strömmar, skickar en färsk bild efter varje tur och använder promptcache och valfritt snabbläge.

## Bra att veta

- Den styr din riktiga dator. Ha inget känsligt öppet som du inte vill att den ska se eller röra.
- Den ser alla skärmar: i början av en uppgift kan Claude ta en översiktsbild av alla skärmar och sedan byta till den skärm den ska jobba på (skärm 1 = längst till vänster). Dexter fungerar bara på huvudskärmen; på de andra klickar Claude med koordinater.
- Första starten laddar ned Whisper-modellen `large-v3-turbo` (cirka 1,6 GB), som är bäst på svenska. Den tolkar på cirka 0,2 s. `--whisper small` är cirka 0,1 s snabbare men hör sämre.
- Claude Code hålls igång i bakgrunden mellan kommandona, och varje kommando skickas med en färsk skärmbild. En enkel fråga om skärmen tar därför cirka 1,5–2 s. När Claude vet att sista åtgärden avslutar uppgiften (pausa, helskärm …) svarar den i samma steg, så en sådan uppgift tar cirka 1,5 s. Konsolen visar hur tiden fördelades efter varje uppgift. Efter ett stopp startas processen om med samma sammanhang. `ny` börjar en helt ny konversation.
