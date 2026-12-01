<service>
  <id>AtlasOllama</id>
  <name>ATLAS HCM local AI (Ollama)</name>
  <description>On-premise language model server for ATLAS HCM. Listens on 127.0.0.1 only.</description>
  <executable>@APP@\ollama\ollama.exe</executable>
  <arguments>serve</arguments>
  <workingdirectory>@APP@\ollama</workingdirectory>
  <env name="OLLAMA_HOST" value="127.0.0.1:11434"/>
  <env name="OLLAMA_MODELS" value="@DATA@\ai\models"/>
  <startmode>Automatic</startmode>
  <delayedAutoStart>true</delayedAutoStart>
  <onfailure action="restart" delay="10 sec"/>
  <onfailure action="restart" delay="30 sec"/>
  <resetfailure>1 hour</resetfailure>
  <stoptimeout>20 sec</stoptimeout>
  <logpath>@DATA@\logs\ai</logpath>
  <log mode="roll-by-size">
    <sizeThreshold>10240</sizeThreshold>
    <keepFiles>4</keepFiles>
  </log>
</service>
