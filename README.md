# Radar Takenos 🇧🇷🇧🇴

Bot de GitHub Actions que revisa la página pública de Takenos aproximadamente cada hora.

## Orden que sigue

1. Abre https://takenos.com/tipo-de-cambio?lang=es
2. En «Quiero enviar dinero a», selecciona Bolivia.
3. Intenta leer exclusivamente una cotización BRL → BOB.
4. Si el valor es **mayor que 2,05 BOB**, envía una captura de pantalla a Telegram.
5. No repite la alerta mientras el valor siga por encima del límite. Si baja a 2,05 o menos y luego vuelve a superarlo, alerta otra vez.

**Importante:** el bot no sustituye la cotización BRL→BOB por las tasas generales USD↔BRL o USD↔BOB. Si Takenos cambia su página o no publica el valor en texto legible, la ejecución falla y avisa que no pudo verificarlo.

## Configuración inicial

En GitHub, abre el repositorio y ve a:

**Settings → Secrets and variables → Actions → New repository secret**

Crea estos dos secretos (sin espacios en los nombres):

- `TELEGRAM_BOT_TOKEN` = token entregado por BotFather.
- `TELEGRAM_CHAT_ID` = tu Chat ID numérico.

No escribas los valores en el código ni en README.

## Permiso para guardar el estado

Ve a:

**Settings → Actions → General → Workflow permissions**

Selecciona **Read and write permissions** y guarda.

El estado se guarda en `data/state.json` para evitar alertas repetidas.

## Primera prueba

1. Abre **Actions**.
2. Selecciona **Radar Takenos**.
3. Pulsa **Run workflow**.
4. Abre la ejecución y revisa los registros.

El horario automático está configurado aproximadamente una vez por hora. GitHub puede retrasar los cron, por lo que no garantiza una ejecución exacta al minuto.

## Limitaciones

- Depende de que la página pública permita seleccionar Bolivia y exponga la cotización BRL→BOB en texto accesible.
- Si Takenos cambia el diseño, los selectores podrían necesitar ajuste.
- El bot solo consulta y envía alertas; no inicia sesión ni realiza transferencias.
