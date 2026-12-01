<service>
  <id>AtlasHcmApi</id>
  <name>ATLAS HCM API</name>
  <description>ATLAS HCM web application and API (FastAPI). Settings: @DATA@\config\.env</description>
  <executable>@APP@\runtime\python\python.exe</executable>
  <arguments>-m airfare_management.setup --log-dir "@DATA@\logs" --run-id service --step SVC serve --env "@DATA@\config\.env"</arguments>
  <workingdirectory>@APP@\app</workingdirectory>
  <env name="PYTHONUTF8" value="1"/>
  <env name="PYTHONDONTWRITEBYTECODE" value="1"/>
  <startmode>Automatic</startmode>
  <delayedAutoStart>true</delayedAutoStart>
  <onfailure action="restart" delay="10 sec"/>
  <onfailure action="restart" delay="30 sec"/>
  <onfailure action="restart" delay="60 sec"/>
  <resetfailure>1 hour</resetfailure>
  <stoptimeout>20 sec</stoptimeout>
  <logpath>@DATA@\logs\service</logpath>
  <log mode="roll-by-size">
    <sizeThreshold>10240</sizeThreshold>
    <keepFiles>8</keepFiles>
  </log>
</service>
