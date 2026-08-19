// Sketch para controlar 8 relés, PWM y leer un sensor analógico desde Python
// Relés: 1..8 mapeados a los pines definidos en relayPins[]
// Compatible con comandos:
//   RELAY <n> ON    (n = 1..8)
//   RELAY <n> OFF   (n = 1..8)
//   PWM <pin> <valor>
//   READ A0 / READ A1

const byte relayPins[] = {4, 5, 6, 7, 8, 9, 10, 11};
const byte defaultPwmPin = 3;
const bool RELAY_ACTIVE_LOW = true;

void setup() {
  Serial.begin(115200);
  delay(500);

  // Inicializa los pines de relé como salida y apaga todos al iniciar.
  for (int i = 0; i < 8; i++) {
    pinMode(relayPins[i], OUTPUT);
    setRelayState(i + 1, false);
  }

  // Inicializa el pin PWM por defecto.
  pinMode(defaultPwmPin, OUTPUT);
  analogWrite(defaultPwmPin, 0);

  // Limpia cualquier dato viejo en el buffer serial.
  while (Serial.available() > 0) {
    Serial.read();
  }
}

void setRelayState(byte relayNumber, bool on) {
  // Valida que el número de relé esté en el rango 1..8.
  if (relayNumber < 1 || relayNumber > 8) {
    return;
  }

  byte pin = relayPins[relayNumber - 1];
  if (RELAY_ACTIVE_LOW) {
    // Relé activo en nivel bajo.
    digitalWrite(pin, on ? LOW : HIGH);
  } else {
    digitalWrite(pin, on ? HIGH : LOW);
  }
}

void loop() {
  // Procesa comandos cuando llegan por serial.
  if (Serial.available() > 0) {
    String command = Serial.readStringUntil('\n');
    command.trim();

    if (command.length() > 0) {
      handleCommand(command);
    }
  }
}

void handleCommand(String command) {
  command.toUpperCase();

  if (command.startsWith("RELAY ")) {
    int firstSpace = command.indexOf(' ');
    int secondSpace = command.indexOf(' ', firstSpace + 1);

    if (secondSpace == -1) {
      Serial.println("ERR FORMAT");
      return;
    }

    int relayNumber = command.substring(firstSpace + 1, secondSpace).toInt();
    String state = command.substring(secondSpace + 1);

    if (relayNumber >= 1 && relayNumber <= 8) {
      if (state == "ON") {
        setRelayState(relayNumber, true);
        Serial.println("OK");
      } else if (state == "OFF") {
        setRelayState(relayNumber, false);
        Serial.println("OK");
      } else {
        Serial.println("ERR STATE");
      }
    } else {
      Serial.println("ERR RELAY");
    }
    return;
  }

  if (command.startsWith("PWM ")) {
    int firstSpace = command.indexOf(' ');
    int secondSpace = command.indexOf(' ', firstSpace + 1);

    if (secondSpace == -1) {
      Serial.println("ERR FORMAT");
      return;
    }

    int pin = command.substring(firstSpace + 1, secondSpace).toInt();
    int value = command.substring(secondSpace + 1).toInt();

    if (pin >= 0 && pin <= 255) {
      pinMode(pin, OUTPUT);
      analogWrite(pin, constrain(value, 0, 255));
      Serial.println("OK");
    } else {
      Serial.println("ERR PWM");
    }
    return;
  }

  if (command.startsWith("READ ")) {
    String channel = command.substring(5);
    channel.trim();

    if (channel == "A0") {
      int value = analogRead(A0);
      Serial.println(value);
      return;
    }

    if (channel == "A1") {
      int value = analogRead(A1);
      Serial.println(value);
      return;
    }

    Serial.println("ERR CHANNEL");
    return;
  }

  Serial.println("ERR UNKNOWN");
}