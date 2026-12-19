USE smart_pg;
SHOW TABLES;
-- Retrieve current bed assignments with resident/room details.
SELECT r.name, rm.number AS room, b.label AS bed, a.start_date
FROM assignments a JOIN residents r ON a.resident_id=r.id
JOIN beds b ON a.bed_id=b.id JOIN rooms rm ON b.room_id=rm.id
WHERE a.end_date IS NULL;
-- Room capacity, occupancy, vacancies (active rooms).
SELECT rm.number,rm.capacity,COUNT(a.id) AS occupied,rm.capacity-COUNT(a.id) AS vacant
FROM rooms rm JOIN beds b ON b.room_id=rm.id
LEFT JOIN assignments a ON a.bed_id=b.id AND a.end_date IS NULL
WHERE rm.status='Active' GROUP BY rm.id,rm.number,rm.capacity;
-- Rent status.
SELECT r.name,b.month,b.amount,COALESCE(SUM(p.amount),0) AS paid,
 b.amount-COALESCE(SUM(p.amount),0) AS outstanding
FROM bills b JOIN residents r ON r.id=b.resident_id
LEFT JOIN payments p ON p.bill_id=b.id GROUP BY b.id,r.name,b.month,b.amount;
-- On leave today.
SELECT r.name,l.start_date,l.expected FROM leaves l JOIN residents r ON r.id=l.resident_id
WHERE r.active=1 AND l.start_date<=CURDATE() AND (l.actual IS NULL OR l.actual>CURDATE());
