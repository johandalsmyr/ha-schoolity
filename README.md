# Schoolity för Home Assistant

Inofficiell integration som hämtar meddelanden, prognoser ("Når målen"), uppgifter/prov och skolans matsedel för en elev från [Schoolity](https://www.schoolity.com).

## Installation

### HACS (anpassat repo)
1. HACS → ⋮ → *Custom repositories* → lägg till `https://github.com/johandalsmyr/ha-schoolity`, kategori **Integration**.
2. Installera **Schoolity** och starta om Home Assistant.

### Manuellt
Kopiera `custom_components/schoolity` till `config/custom_components/` och starta om.

## Konfiguration
*Inställningar → Enheter och tjänster → Lägg till integration → Schoolity*. Ange e-post och lösenord. Elev-ID (t.ex. `s1Ab2Cd`) är valfritt – utan det används första eleven på kontot.

## Entiteter
| Entitet | Beskrivning |
|---|---|
| `sensor.…_meddelanden` | Antal meddelanden; de senaste 10 finns som attribut |
| `sensor.…_prognos` | `Når målen`, `Risk i N ämnen` eller `Ingen prognos`; per kurs (prognos + senaste betyg, t.ex. `Når målen · åk 6 HT: C`) och alla terminers betyg som attribut |
| `binary_sensor.…_risk_att_inte_na_malen` | På om någon kurs har annan prognos än "Når målen" |
| `sensor.…_kommande_uppgifter` | Antal prov/läxor med datum från idag; nästa uppgift och listor som attribut |
| `sensor.…_lunch_idag` | Dagens lunch; hela veckans matsedel som attribut (kräver att skolan har en sida "Matsedel" i Schoolity) |

Data hämtas var 30:e minut (betyg högst var 6:e timme).

## Händelser
- `schoolity_new_message` – nytt meddelande: `student`, `title`, `author`, `text`
- `schoolity_new_assignment` – ny uppgift/prov: `student`, `subject`, `title`, `description`, `due`

Exempel på notis:

```yaml
trigger:
  - platform: event
    event_type: schoolity_new_message
action:
  - service: notify.mobile_app_telefon
    data:
      title: "{{ trigger.event.data.title }}"
      message: "{{ trigger.event.data.text[:200] }}"
```

## Felsökning
Integrationen använder Schoolitys interna GWT-RPC-gränssnitt. När Schoolity släpper en ny version syns `IncompatibleRemoteServiceException` i loggen, och hasharna i `const.py` behöver uppdateras.

Debug-loggning:
```yaml
logger:
  logs:
    custom_components.schoolity: debug
```
Debugloggen innehåller namn, meddelanden och skolans namespace. Rensa bort sådant innan du delar loggen i en issue.

*Inte kopplad till eller godkänd av Schoolity.*
