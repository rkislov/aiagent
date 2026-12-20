// Fixed features only. No raw phrases, customer names or token vocabulary in the weights.
export const classes = ['NONE', 'PERSON', 'ORG', 'PRIVATE', 'ADDRESS', 'INTERNAL'];
const contexts = [
  ['role', /(?:^|[^а-яё])(?:директор[а-яё]*|представител[а-яё]*|сотрудник[а-яё]*|исполнител[ьяюем]|руководител[а-яё]*|юрист[а-яё]*|менеджер[а-яё]*|подписант[а-яё]*|контактное лицо|ответственн(?:ый|ая)|контакт|фио|подписал[аи]?|в лице|куратор[а-яё]*)$/iu],
  ['company', /(?:^|[^а-яё])(?:компани[а-яё]+|контрагент[а-яё]*|фирм[а-яё]+|организаци[а-яё]+|поставщик[а-яё]*|подрядчик[а-яё]*|заказчик[а-яё]*|работодатель|партн[её]р[а-яё]*|страховщик[а-яё]*|ооо|пао|зао|ао|ип)$/iu],
  ['brand', /(?:^|[^а-яё])(?:бренд[а-яё]*|проект[а-яё]*|продукт[а-яё]*|сервис[а-яё]*|платформ[а-яё]+|приложени[еяюи]|кодовое (?:имя|название)|торгов[а-яё]+ марк[а-яё]+|систем[а-яё]+)$/iu],
  ['place', /(?:^|[^а-яё])(?:проживает|адрес[а-яё]*|местонахождение|место жительства|место поставки|город|г\.|ул\.|улиц[аеы]|проспект|переулок)$/iu],
  ['document', /(?:^|[^а-яё])(?:договор[а-яё]*|приказ[а-яё]*|инструкци[а-яё]+|распоряжени[а-яё]+|соглашени[а-яё]+|акт[а-яё]*|регламент[а-яё]*|доверенност[а-яё]+)$/iu],
  ['generic', /(?:раздел|глава|статья|пункт|закон[а-яё]*|термин|именуем[а-яё]+|далее|понятие|слово|сторон[а-яё]+|срок|приложение к)$/iu],
];
// Candidate boundaries stay within a single line. Matches are exact slices of the input.
const phrases = /[«“"][^»”"\n\r]{2,100}[»”"]|[А-ЯЁA-Z0-9][\p{L}\p{N}_-]{1,48}(?:[./][\p{L}\p{N}_-]{1,32}){0,3}(?:[ \t\u00a0]+[А-ЯЁA-Z][\p{L}\p{N}_-]{1,48}){0,3}/gu;
const legalTerm = /^(?:ООО|АО|ОАО|ПАО|ЗАО|ИП|НКО|Сторон[аы]|Поставщик|Покупатель|Заказчик|Подрядчик|Исполнитель|Представитель|Директор|Арендодатель|Арендатор|Компания|Работник|Работодатель|Обществ[оа]|Договор|Устав|Товар|Предмет договора|Соглашение|Срок действия|Общие положения|Российск[а-яё]+ Федераци[а-яё]+|Гражданский кодекс|ГК РФ|НДС|ИНН|ОГРН|КПП|БИК|ОБЯЗАННОСТИ СТОРОН|Паспорт|Сторона 1|Сторона 2)$/iu;
const title = /^[А-ЯЁ][а-яё-]+$/u;
const surname = /(?:ев|ов|ин|ын|ский|ская|енко|ова|ева|ина|ына|цкий|цкая|еву|ову|ину|евым|овым|овой|евой|ич)$/iu;
const heading = /^(?:Директор|Сотрудник|Подписант|Юрист|Представитель|ФИО|Ответственный|Компания|Поставщик|Заказчик|Контрагент|Фирма|Проект|Сервис|Бренд|Продукт|Платформа|Приложение|ООО|АО|ПАО|ЗАО|ИП|Город|Улица|Адрес|Куратор|Подрядчик|Менеджер|Система|Организация|Подписал[аи]?)[ \t\u00a0]+/u;

export function* candidates(text) {
  if (!/[А-ЯЁA-Z]/u.test(text)) return;
  for (const match of text.matchAll(phrases)) {
    const quoted = /^[«“"]/.test(match[0]);
    const strip = quoted ? 1 : (heading.exec(match[0])?.[0].length || 0);
    const start = match.index + strip;
    const value = quoted ? match[0].slice(1,-1) : match[0].slice(strip);
    if (!/[А-ЯЁA-Z]/u.test(value) || legalTerm.test(value) || value.length<3 ||
        (!quoted && /[\p{L}\p{N}_]/u.test(text[start-1] || ''))) continue;
    const prefix = text.slice(Math.max(0,start-64),quoted ? match.index : start);
    const before = prefix.replace(/[ \t:№#=—–-]+$/u,'');
    const words = value.split(/\s+/);
    const f = ['bias','size'+Math.min(4,words.length),quoted?'quoted':'bare'];
    // Context features refer to a fixed vocabulary, not user-provided strings.
    const cues = contexts.filter(([,test]) => test.test(before)).map(([key]) => key);
    if (!cues.length) f.push('neutral');
    if (/№[ \t]*$/.test(prefix)) f.push('serial');
    if (/[А-ЯЁA-Z].*\d/.test(value)) f.push('mixed');
    if (/\d/.test(value)) f.push('digits');
    if (/[a-zA-Z]/.test(value)) f.push('latin');
    if (value === value.toUpperCase()) f.push('caps');
    if (words.length>1 && words.every(w=>title.test(w))) f.push('titles');
    if (words.some(w=>surname.test(w))) {
      f.push('surname');
      if (words.length===2 && words.every(w=>title.test(w))) {
        f.push('namePair');
        if (/^(?:Александр|Натал|Иван|Петр|Пётр|Серге|Светлан|Павел|Андре|Арт[её]м|Никола|Алексей|Максим|Роман|Анн[аыу]|Дарь|Ирин|Елен|Мари[яи]|Олег|Кирилл|Михаил|Игор|Дмитри|Ольг|Юли[яи])/u.test(words.find(w=>!surname.test(w)) || '')) f.push('given');
      }
    }
    if (legalTerm.test(words[0])) f.push('genericStart');
    if (/^[ \t]*(?:подписал|действующ|уведомил|именуем|выступает|представля)/iu.test(text.slice(start+value.length,start+value.length+26))) f.push('action');
    yield {start, value, features:[...f,...cues.flatMap(cue=>f.map(t=>cue+'_'+t))]};
  }
}

export function posterior(features, weights) {
  const score=classes.map(()=>0);
  for (const f of features) {
    const w=weights[f];
    if (w) for (let i=0;i<score.length;i++) score[i]+=w[i];
  }
  const max=Math.max(...score);
  const exp=score.map(s=>Math.exp(s-max));
  const sum=exp.reduce((a,b)=>a+b,0);
  return exp.map(x=>x/sum);
}

export function* infer(text, weights) {
  for (const {start,value,features} of candidates(text)) {
    const probs=posterior(features, weights);
    const i=probs.indexOf(Math.max(...probs));
    if (i && probs[i]>=0.78) yield {start,kind:classes[i],value};
  }
}
