import fs from 'node:fs'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import Diagram from '../../frontend/src/Diagram.jsx'
import {parseDiagram} from '../../frontend/src/diagram-format.js'

for (const name of fs.readdirSync('diagrams').filter(file=>file.endsWith('.json'))) {
  const graph = parseDiagram(fs.readFileSync('diagrams/'+name,'utf8'))
  const markup = renderToStaticMarkup(<Diagram graph={graph}/>)
  const svg = markup.match(/<div class="dg-stage">(<svg.*?<\/svg>)/s)?.[1]
  if (!svg) throw Error('Нет SVG для '+name)
  fs.writeFileSync('diagrams/'+name.slice(0,-5)+'.svg',
    svg.replace(/style="[^"]*"/,'xmlns="http://www.w3.org/2000/svg"')+'\n')
}
