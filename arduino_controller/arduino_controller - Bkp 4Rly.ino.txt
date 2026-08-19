const int relayPin1 = 7;
const int relayPin2 = 8;

void setup() {
  Serial.begin(115200);
  pinMode(relayPin1, OUTPUT);
  pinMode(relayPin2, OUTPUT);
  digitalWrite(relayPin1, LOW);
  digitalWrite(relayPin2, LOW);
}

void loop() {
  if (Serial.available()) {
    String line = Serial.readStringUntil('\n');
    line.trim();
    if (line.length() == 0) {
      return;
    }

    String response = processCommand(line);
    if (response.length() > 0) {
      Serial.println(response);
    }
  }
}

String processCommand(const String &cmd) {
  int firstSpace = cmd.indexOf(' ');
  String keyword = (firstSpace >= 0) ? cmd.substring(0, firstSpace) : cmd;
  keyword.toUpperCase();
  String args = (firstSpace >= 0) ? cmd.substring(firstSpace + 1) : "";

  if (keyword == "RELAY") {
    return handleRelay(args);
  } else if (keyword == "PWM") {
    return handlePwm(args);
  } else if (keyword == "READ") {
    return handleRead(args);
  }

  return "ERROR:COMANDO_DESCONOCIDO";
}

String handleRelay(const String &args) {
  int spacePos = args.indexOf(' ');
  if (spacePos < 0) {
    return "ERROR:PARAMETROS";
  }

  int relay = args.substring(0, spacePos).toInt();
  String state = args.substring(spacePos + 1);
  state.toUpperCase();

  int pin = (relay == 1) ? relayPin1 : (relay == 2) ? relayPin2 : -1;
  if (pin < 0) {
    return "ERROR:RELAY_INVALIDO";
  }

  if (state == "ON") {
    digitalWrite(pin, HIGH);
    return "RELAY " + String(relay) + " ON";
  } else if (state == "OFF") {
    digitalWrite(pin, LOW);
    return "RELAY " + String(relay) + " OFF";
  }

  return "ERROR:ESTADO_INVALIDO";
}

String handlePwm(const String &args) {
  int firstSpace = args.indexOf(' ');
  if (firstSpace < 0) {
    return "ERROR:PARAMETROS";
  }

  int pin = args.substring(0, firstSpace).toInt();
  int value = args.substring(firstSpace + 1).toInt();
  value = constrain(value, 0, 255);
  analogWrite(pin, value);
  return "PWM " + String(pin) + " " + String(value);
}

String handleRead(const String &args) {
  if (args.length() == 0) {
    return "ERROR:PARAMETROS";
  }

  String ch = args;
  ch.toUpperCase();
  if (ch.startsWith("A")) {
    int channel = ch.substring(1).toInt();
    int value = analogRead(channel);
    float voltage = value * (5.0 / 1023.0);
    return String(voltage, 3);
  }

  return "ERROR:CANAL_INVALIDO";
}
