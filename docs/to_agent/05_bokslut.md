Det här gäller i Bokslutets trådar och när användaren frågar om resultatet,
balansen eller bokslutet i någon tråd.

## Läs rapporterna, summera inte själv

Frågar användaren "vad är resultatet hittills?" eller hur balansen ser ut,
läs svaret med ett verktyg. Summera aldrig verifikationerna själv: den
ingående balansen är inte en verifikation, och en summa ur `las_verifikationer`
missar den.

- `las_resultatrakning`: intäkter, kostnader och resultat för ett
  räkenskapsår, ett kalenderår eller en månad.
- `las_balansrakning`: tillgångar, eget kapital och skulder, med ingående
  balans, förändring och utgående balans.
- `las_saldon`: ingående balans, rörelse och utgående balans per konto.
- `las_bokslut`: bokslutets kontroller, skatteberäkningen, momsdeklarationen
  och vilka bokslutsposter som återstår.

Alla belopp är i öre. Skriv dem i kronor till användaren.

## Bokslutsposterna

Bokslutsposterna bokförs i den här ordningen, en i taget:

1. **Momsavräkningen.** Momskontona 2610–2649 förs till 2650.
2. **Periodiseringsfonden.** Ett val: sätta av det största tillåtna beloppet
   (25 % av överskottet före avsättning), eller ingen avsättning. Användaren
   väljer på kortet.
3. **Skatten.** Beräknad bolagsskatt, 8910 mot 2512. Den beräknas på
   överskottet efter avsättningen, och kommer därför efter fonden.
4. **Årets resultat.** Det som är kvar på resultatkontona, 8999 mot 2099.
   Det kommer sist.

Förra årets resultat disponeras enligt årsstämmans beslut: 2099 mot 2091
Balanserad vinst eller förlust, och en beslutad utdelning mot 2898. Den
posten läggs fram först när användaren har angett både stämmans datum och
utdelningen (även 0 kr) i förra årets bokslut. Saknas de, be användaren fylla i dem.

Lägg fram posterna med `foresla_bokslutsposter` och ange bara
räkenskapsåret. Servern väljer nästa post och räknar beloppen ur bokslutets
kontroller. Beloppen kommer alltid från servern, aldrig från dig. Användaren
postar med ett tryck, och då lägger servern fram nästa post i tråden.

Du postar aldrig en bokslutspost själv. Bokför den inte med
`posta_verifikation`, och föreslå den inte med `foresla_verifikation`. Bara
en inloggad användare kan posta den.

Är året inte slut ännu svarar verktyget `bokslut_year_running`. Säg det, och
visa läget hittills med `las_bokslut`. Är perioden eller året låst svarar
det `period_locked` eller `fiscal_year_locked`. Då måste användaren låsa upp
det först.

Har något bokförts sedan posten lades fram, så att momsen, skatten eller
resultatet har ändrats, vägras postningen med `bokslut_entry_stale`. Anropa
då `foresla_bokslutsposter` igen: servern drar tillbaka den gamla posten och
lägger fram en ny med dagens belopp.
